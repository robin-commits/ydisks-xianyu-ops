"""Check the installed package using only a generated test admin and local fixtures."""
import http.cookiejar
import json
import secrets
import socket
import urllib.request

base = "http://127.0.0.1:59188"
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
health = json.load(client.open(base + "/health", timeout=4))
assert health["database"] == "ok" and health["version"] == "1.1.0+item-copy.52"
page = client.open(base + "/", timeout=4).read()
assert b"/static/assets/" in page
payload = json.dumps({"password": secrets.token_urlsafe(24)}).encode()
request = urllib.request.Request(base + "/api/v1/session/initialize", data=payload,
                                 headers={"Content-Type": "application/json"})
assert json.load(client.open(request, timeout=8))["success"]
selection = json.load(client.open(base + "/api/v1/selection", timeout=8))
assert selection["heat_history"]["directions"]["ranked"] == []
assert selection["options"]["minimum"] == "0.5" and selection["options"]["maximum"] == "5"
assert not selection["ranking_source"]["available"]
assert not {"topics","category","keyword"}.intersection(selection["options"])
report = urllib.request.Request(base + "/api/v1/selection", data=b'{"action":"trial_report"}',
                                headers={"Content-Type":"application/json"})
assert json.load(client.open(report, timeout=8))["rows"] == []
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as reader:
    reader.settimeout(8)
    reader.connect("/run/ydisks-selection-browser.sock")
    reader.sendall(b'{"owner":"1","mode":"detail_batch","ids":[]}')
    reader.shutdown(socket.SHUT_WR)
    with reader.makefile("rb") as reply:
        assert json.load(reply)["error"] == "没有可用账号"
print("Dashboard, SQLite, first-run admin, selection API and empty account check passed")
