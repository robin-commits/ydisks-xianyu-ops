"""Use the existing server-side Netdisk service. No credential store in this job."""

import datetime
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = "/Ydisks业务备份"
STATE = Path("/var/lib/ydisks-business-backup")
SOURCE = Path("/var/lib/ydisks-business-export/latest.zip")
WORKER = Path("/opt/ydisks-baidu-delivery")
PATTERN = re.compile(
    "ydisks-business-[0-9]{8}-[0-9]{6}-[0-9a-f]{12}(?:[.]jsonl[.]gz[.]age|[.]zip)"
)
BLOCK = 4 * 1024 * 1024
MAX = 256 * 1024 * 1024
TZ = datetime.timezone(datetime.timedelta(hours=8))


class Problem(Exception):
    pass


def check(ok, code):
    if not ok:
        raise Problem(code)


def digest(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def compact(data):
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


class Disk:
    def __init__(self):
        urllib.request.install_opener(
            urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        )
        sys.path.insert(0, str(WORKER))
        import worker

        check(
            worker.ORIGIN == "https://pan.baidu.com"
            and worker.CATALOG_ROOT.strip("/")
            and worker.CATALOG_ROOT.split("/")[1] != ROOT[1:],
            "directory isolation",
        )
        self.api = worker.api
        self.profile = worker.BASE / "auth.json"

    def authorize_request(self, req):
        # The worker hosts an existing Netdisk web session. Apply browser cookie
        # scope only for the two official HTTPS transfer endpoints. Never forward on a redirect.
        endpoint = (req.get_method(), req.host, req.selector.split("?")[0])
        target = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
        check(
            req.type == "https"
            and endpoint
            in (
                ("POST", "c.pcs.baidu.com", "/rest/2.0/pcs/superfile2"),
                ("GET", "d.pcs.baidu.com", "/rest/2.0/pcs/file"),
            ),
            "Netdisk endpoint",
        )
        check(
            validname(target.get("path", [""])[0])
            and target.get("method")
            == (["download"] if req.get_method() == "GET" else ["upload"]),
            "Netdisk scope",
        )
        jar = http.cookiejar.CookieJar()
        for c in json.loads(self.profile.read_text())["cookies"]:
            domain = str(c.get("domain", "")).lower()
            # The existing server's older key/value-only Baidu profile also
            # supports native PCS authentication. Restrict to that first-party
            # credential and the exact HTTPS transfer request validated above.
            if "domain" not in c and c.get("name") == "BDUSS":
                domain = req.host
            if domain not in {".baidu.com", ".pcs.baidu.com", "." + req.host, req.host}:
                continue
            path = c.get("path") or "/"
            expires = int(c.get("expires") or -1)
            if expires > 0 and expires < time.time():
                continue
            jar.set_cookie(
                http.cookiejar.Cookie(
                    0,
                    c["name"],
                    c["value"],
                    None,
                    False,
                    domain,
                    True,
                    domain.startswith("."),
                    path,
                    True,
                    True,
                    expires if expires > 0 else None,
                    True,
                    None,
                    None,
                    {},
                )
            )
        jar.add_cookie_header(req)
        check(req.has_header("Cookie"), "upload requires scoped authorization")

    def call(self, method, params=None, body=None, missing=False):
        route = (
            "/api/"
            + method
            + "?"
            + urllib.parse.urlencode(
                dict(channel="chunlei", app_id=250528, **(params or {}))
            )
        )
        resp = self.api(route, body)
        code = int(resp.get("errno", -10000))
        if missing and code == -9:
            return None
        check(code == 0, method + " err " + str(code))
        return resp

    def directory(self):
        entries = self.call("filemetas", dict(target=compact([ROOT]), dlink=0))["info"]
        check(
            len(entries) == 1
            and entries[0].get("path") == ROOT
            and int(entries[0].get("isdir", 0)) == 1,
            "backup folder not found",
        )
        item = entries[0]
        check(
            item.get("fs_id") and int(item.get("share", -1)) == 0, "folder not private"
        )
        return hashlib.sha256(str(item["fs_id"]).encode()).hexdigest()

    def listing(self, create=False):
        params = dict(dir=ROOT, page=1, num=1000, order="name", desc=1)
        response = self.call("list", params)
        items = response["list"]
        check(isinstance(items, list) and len(items) < 1000, "directory too large")
        return {x["path"]: x for x in items if not x.get("isdir")}

    def readback(self, path, expected):
        check(validname(path) and 1024 < expected < MAX, "read-back path or size")
        q = urllib.parse.urlencode(dict(method="download", app_id=250528, path=path))
        url = "https://d.pcs.baidu.com/rest/2.0/pcs/file?" + q
        for attempt in range(4):
            u = urllib.parse.urlsplit(url)
            check(
                u.scheme == "https"
                and u.hostname
                and not u.username
                and not u.password
                and u.port in (None, 443)
                and (
                    u.hostname in ("d.pcs.baidu.com", "pcs.baidu.com")
                    or u.hostname.endswith((".pcs.baidu.com", ".baidupcs.com"))
                ),
                "download destination",
            )
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://pan.baidu.com/",
                    "Accept-Encoding": "identity",
                },
            )
            if attempt == 0:
                self.authorize_request(req)
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    check(resp.status == 200, "download status")
                    data = resp.read(expected + 1)
                    check(
                        len(data) == expected
                        and data.startswith(
                            b"PK\x03\x04"
                            if path.endswith(".zip")
                            else b"age-encryption.org/v1\n"
                        ),
                        "download size or type",
                    )
                    return hashlib.sha256(data).hexdigest()
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code in (301, 302, 303, 307, 308):
                        url = urllib.parse.urljoin(url, exc.headers["Location"])
                        continue
                    try:
                        status = int(json.loads(exc.read(4096)).get("error_code", 0))
                    except Exception:
                        status = 0
                    raise Problem(
                        "download HTTP " + str(exc.code) + " service " + str(status)
                    ) from None
        raise Problem("too many download redirects")

    def block(self, path, uid, seq, data):
        # Send just one archive block.
        q = dict(
            method="upload",
            app_id=250528,
            channel="chunlei",
            clienttype=0,
            web=1,
            path=path,
            uploadid=uid,
            partseq=seq,
        )
        url = (
            "https://c.pcs.baidu.com/rest/2.0/pcs/superfile2?"
            + urllib.parse.urlencode(q)
        )
        b = secrets.token_hex(20)
        body = (
            (
                "--"
                + b
                + '\r\nContent-Disposition: form-data; name="file"; filename="blob"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode()
            + data
            + ("\r\n--" + b + "--\r\n").encode()
        )
        req = urllib.request.Request(
            url,
            body,
            {
                "Content-Type": "multipart/form-data; boundary=" + b,
                "Origin": "https://pan.baidu.com",
                "Referer": "https://pan.baidu.com/",
                "User-Agent": "Mozilla/5.0",
            },
        )
        self.authorize_request(req)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                obj = json.load(r)
        except urllib.error.HTTPError as exc:
            try:
                err = json.loads(exc.read(4096))
                status = int(err.get("error_code", err.get("errno", 0)))
            except Exception:
                status = 0
            raise Problem(
                "part HTTP " + str(exc.code) + " service " + str(status)
            ) from None
        check(
            obj.get("md5", "").lower() == digest(data),
            "block verification " + str(int(obj.get("error_code", -1))),
        )

    def put(self, path, data):
        check(validname(path), "path mismatch")
        hashes = [digest(data[i : i + BLOCK]) for i in range(0, len(data), BLOCK)]
        form = dict(
            path=path, size=len(data), isdir=0, rtype=0, block_list=compact(hashes)
        )
        pre = self.call("precreate", body=dict(form, autoinit=1))
        if int(pre.get("return_type", 0)) == 2:
            return
        uid = pre.get("uploadid")
        check(uid and isinstance(uid, str), "no upload slot")
        for seq in pre.get("block_list", list(range(len(hashes)))):
            seq = int(seq)
            check(0 <= seq < len(hashes), "part out of range")
            self.block(path, uid, seq, data[seq * BLOCK : (seq + 1) * BLOCK])
        result = self.call("create", dict(a="commit"), dict(form, uploadid=uid))
        check(result.get("path", path) == path, "unexpected path")

    def trash(self, rec):
        check(validname(rec["path"]), "unknown archive")
        check(matches(rec, self.listing().get(rec["path"])), "changed before rotation")
        check(
            self.readback(rec["path"], rec["size"]) == rec["sha256"], "changed backup"
        )
        check(matches(rec, self.listing().get(rec["path"])), "changed before rotation")
        response = self.call(
            "filemanager",
            {"opera": "delete", "async": 0, "onnest": "fail"},
            dict(filelist=compact([rec["path"]])),
        )
        check(
            all(int(x.get("errno", 0)) == 0 for x in response.get("info", [])),
            "rotation denied",
        )
        check(rec["path"] not in self.listing(), "rotation not confirmed")


def validname(path):
    return path.startswith(ROOT + "/") and bool(
        PATTERN.fullmatch(path[len(ROOT) + 1 :])
    )


def matches(rec, entry):
    return bool(
        entry
        and rec.get("fs_id")
        and str(entry["fs_id"]) == str(rec["fs_id"])
        and entry["path"] == rec["path"]
        and int(entry["size"]) == rec["size"]
        and str(entry.get("md5") or "") == rec["remote_tag"]
    )


def fingerprint(path, entry, size):
    check(
        validname(path)
        and entry
        and entry.get("fs_id")
        and int(entry["size"]) == size
        and entry["path"] == path,
        "remote file or size mismatch",
    )
    # Netdisk's list field is an opaque change indicator, not a local digest.
    return dict(
        path=path,
        fs_id=str(entry["fs_id"]),
        size=size,
        remote_tag=str(entry.get("md5") or ""),
    )


def verify_file(disk, path, size, sha):
    check(
        validname(path)
        and path.endswith(("-" + sha[:12] + ".jsonl.gz.age", "-" + sha[:12] + ".zip"))
        and re.fullmatch("[0-9a-f]{64}", sha),
        "invalid backup reference",
    )
    for pause in (0, 2, 5, 10):
        if pause:
            time.sleep(pause)
        entry = disk.listing().get(path)
        if entry and int(entry["size"]) == size:
            break
    rec = fingerprint(path, entry, size)
    check(disk.readback(path, size) == sha, "SHA-256 read-back verification failed")
    current = disk.listing().get(path)
    check(matches(rec, current), "changed during verification")
    check(int(current.get("share", -1)) == 0, "backup file not private")
    rec["sha256"] = sha
    return rec


def save(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        f.write(compact(data))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def sync(disk, source=SOURCE, state=STATE):
    check(
        0 <= time.time() - source.stat().st_mtime < 1800
        and 1024 < source.stat().st_size < MAX,
        "stale or invalid export",
    )
    data = source.read_bytes()
    from archivecheck import verify

    report = verify(data)
    pin = state / "folder.json"
    identity = disk.directory()
    if pin.exists():
        check(
            json.loads(pin.read_text())["id"] == identity, "backup destination changed"
        )
    else:
        save(pin, {"id": identity})
    db = state / "verified.json"
    rows = json.loads(db.read_text()) if db.exists() else []
    check(
        isinstance(rows, list)
        and all(validname(r["path"]) for r in rows)
        and len({r["path"] for r in rows}) == len(rows),
        "invalid index",
    )
    listing = disk.listing()
    sha = hashlib.sha256(data).hexdigest()
    stamp = datetime.datetime.fromtimestamp(source.stat().st_mtime, TZ).strftime(
        "%Y%m%d-%H%M%S"
    )
    path = ROOT + "/ydisks-business-" + stamp + "-" + sha[:12] + ".zip"
    # Record the exact intended archive before uploading. A subsequent run
    # can verify a completed upload after a transient outage without re-upload.
    pending = state / "pending.json"
    if pending.exists():
        prior = json.loads(pending.read_text())
        if (
            prior["path"] != path
            and prior["path"] in listing
            and not any(r["path"] == prior["path"] for r in rows)
        ):
            try:
                adopted = verify_file(
                    disk, prior["path"], prior["size"], prior["sha256"]
                )
            except Problem as exc:
                if str(exc) not in (
                    "SHA-256 read-back verification failed",
                    "remote file or size mismatch",
                    "download size or type",
                ):
                    raise
                # Quarantine only the reference. Leave the unverified cloud file untouched.
                save(state / ("unverified-" + prior["sha256"] + ".json"), prior)
                print(
                    "previous upload could not be verified; kept outside rotation",
                    file=sys.stderr,
                )
            else:
                rows.append(adopted)
                save(db, rows)
    save(pending, dict(path=path, size=len(data), sha256=sha))
    check(disk.directory() == identity, "backup destination changed")
    if path not in listing:
        disk.put(path, data)
    rec = verify_file(disk, path, len(data), sha)
    if not any(x["path"] == path for x in rows):
        rows.append(rec)
    else:
        check(rec in rows, "unexpected remote identity")
    save(db, rows)
    pending.unlink(missing_ok=True)
    listing = disk.listing()
    check(matches(rec, listing.get(path)), "new archive missing")
    active = sorted(
        (r for r in rows if matches(r, listing.get(r["path"]))), key=lambda r: r["path"]
    )
    for old in active[:-7]:
        current = disk.listing()
        check(
            old["path"] != path
            and all(matches(r, current.get(r["path"])) for r in active[-7:]),
            "retention suspended",
        )
        check(disk.directory() == identity, "backup destination changed")
        disk.trash(old)
        rows.remove(old)
        save(db, rows)
    save(
        state / "success.json",
        dict(
            time=int(time.time()),
            sha256=sha,
            filename=path.split("/")[-1],
            size=len(data),
            available=min(7, len(active)),
            verification="download-sha256",
            tables=report["tables"],
            rows=report["rows"],
            format=report["format"],
        ),
    )
    print(
        "verified",
        path.split("/")[-1],
        len(data),
        "retained",
        min(7, len(active)),
        flush=True,
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sync(Disk())
    except Exception as e:
        print(
            "upload failed",
            str(e) if type(e) is Problem else type(e).__name__,
            file=sys.stderr,
        )
        sys.exit(1)
