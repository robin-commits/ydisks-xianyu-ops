import hashlib
import io
import json
import sys
import tempfile
import types
import unittest.mock as mock
import urllib.parse
from pathlib import Path

import drive

bucket = {}
parts = []
payload = b"PK\x03\x04" + b"x" * (drive.BLOCK + 42)


path = (
    drive.ROOT
    + f"/ydisks-business-20000102-030000-{hashlib.sha256(payload).hexdigest()[:12]}.zip"
)


def api(route, body):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(route).query)
    req = route.split("?", 1)[0]
    if req == "/api/list":
        assert q["dir"] == [drive.ROOT]
        return {"errno": 0, "list": list(bucket.values())}
    if req == "/api/precreate":
        assert body["path"] == path and body["size"] == len(payload)
        return {"errno": 0, "uploadid": "upload-id", "block_list": [0, 1]}
    if req == "/api/create":
        assert body["path"] == path and body["rtype"] == 0
        assert b"".join(parts) == payload
        bucket[path] = {
            "path": path,
            "md5": drive.digest(payload),
            "size": len(payload),
            "fs_id": 332,
        }
        return {"errno": 0, "path": path}
    if req == "/api/filemanager":
        assert json.loads(body["filelist"]) == [path]
        del bucket[path]
        return {"errno": 0}
    raise AssertionError("bad endpoint")


def urlopen(r, timeout):
    u = urllib.parse.urlparse(r.full_url)
    if u.hostname == "d.pcs.baidu.com":
        assert r.get_header("Cookie") == "example=mock"
        assert urllib.parse.parse_qs(u.query)["path"] == [path]
        resp = io.BytesIO(payload)
        resp.status = 200
        return resp
    assert (
        u.hostname == "c.pcs.baidu.com"
        and r.get_header("Cookie") == "example=mock"
        and "token" not in u.query
    )
    q = urllib.parse.parse_qs(u.query)
    assert q["path"] == [path] and q["partseq"] == [str(len(parts))]
    content = r.data.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
    parts.append(content)
    return io.BytesIO(json.dumps({"md5": drive.digest(content)}).encode())


tmp = tempfile.TemporaryDirectory()
root = Path(tmp.name)
(root / "auth.json").write_text(
    json.dumps(
        dict(
            cookies=[
                dict(name="example", value="mock", domain=".baidu.com"),
                dict(name="private", value="testonly", domain="pan.baidu.com"),
                dict(
                    name="ignored", value="testonly", domain=".baidu.com", path="/abc/"
                ),
                dict(name="expired", value="testonly", domain=".baidu.com", expires=1),
            ]
        )
    )
)
sys.modules["worker"] = types.SimpleNamespace(
    BASE=root, ORIGIN="https://pan.baidu.com", CATALOG_ROOT="/发货", api=api
)
with mock.patch("urllib.request.urlopen", urlopen):
    d = drive.Disk()
    old = (root / "auth.json").read_text()
    (root / "auth.json").write_text(
        json.dumps(
            {
                "cookies": [
                    {"name": "BDUSS", "value": "unit-test-only"},
                    {"name": "other", "value": "ignore"},
                ]
            }
        )
    )
    probe = urllib.request.Request(
        "https://c.pcs.baidu.com/rest/2.0/pcs/superfile2?"
        + urllib.parse.urlencode(dict(path=path, method="upload")),
        b"block",
    )
    d.authorize_request(probe)
    assert probe.get_header("Cookie") == "BDUSS=" + "unit-test-only"
    (root / "auth.json").write_text(old)
    for url in [
        "https://example.org/rest/2.0/pcs/superfile2",
        "http://c.pcs.baidu.com/rest/2.0/pcs/superfile2",
        "https://c.pcs.baidu.com/other",
    ]:
        try:
            d.authorize_request(urllib.request.Request(url))
        except drive.Problem:
            pass
        else:
            raise AssertionError("scope")
    assert not d.listing()
    d.put(path, payload)
    assert len(parts) == 2
    r = drive.fingerprint(path, d.listing()[path], len(payload))
    r["sha256"] = hashlib.sha256(payload).hexdigest()
    bucket[path]["fs_id"] = 331
    try:
        d.trash(r)
    except drive.Problem:
        pass
    else:
        raise AssertionError("changed file")
    assert path in bucket
    bucket[path]["fs_id"] = 332
    d.trash(r)
    assert not bucket
    print(
        "mock 2 blocks, only domain-scoped test authorization on Baidu upload host, identity check before rotation: OK"
    )
