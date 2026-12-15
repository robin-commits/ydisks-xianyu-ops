"""Check the installed package using only a generated test admin and local fixtures."""
import hashlib
import subprocess
import tempfile
from pathlib import Path
import http.cookiejar
import json
import secrets
import socket
import urllib.request

base = "http://127.0.0.1:59188"
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
health = json.load(client.open(base + "/health", timeout=4))
assert health["database"] == "ok" and health["version"] == "1.1.0+item-copy.98"
page = client.open(base + "/", timeout=4).read()
assert b"/static/assets/" in page
payload = json.dumps({"password": secrets.token_urlsafe(24)}).encode()
request = urllib.request.Request(base + "/api/v1/session/initialize", data=payload,
                                 headers={"Content-Type": "application/json"})
assert json.load(client.open(request, timeout=8))["success"]
selection = json.load(client.open(base + "/api/v1/selection", timeout=8))
assert "combined" not in selection and selection["account_policy"]["rotation"]
assert selection["history_total"] == 0 and "candidates" not in selection["heat_history"]
assert selection["heat_history"]["rising_windows"]["1"] == []
assert selection["heat_history"]["directions"]["ranked"] == []
assert selection["options"]["minimum"] == "0.5" and selection["options"]["maximum"] == "5"
assert selection["sample_board"]["total"]==0 and selection["sample_board"]["items"]==[]
assert not selection["ranking_source"]["available"]
assert not {"topics","category","keyword"}.intersection(selection["options"])
report = urllib.request.Request(base + "/api/v1/selection", data=b'{"action":"trial_report"}',
                                headers={"Content-Type":"application/json"})
assert json.load(client.open(report, timeout=8))["rows"] == []
# 仅在 CI 全新安装中验证一次合成快照从命令行导入到已登录 API 的全链路。
root = Path('/opt/ydisks-xianyu-helper')
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder)/'fixture.jsonl'
    row = dict(item_id='1000001',seller_id='100001',title='合成 PDF',description='百度网盘发货',
               price_kind='fixed',status='在售',price='1',want_count=9,collect_count=2,browse_count=15)
    path.write_bytes(json.dumps(row).encode()+b'\n')
    subprocess.run(['python3','selection/sitewide.py',str(path),'--scope','goofish-all-active',
                    '--as-of','1700000000','--source-url','https://example.org/ci-fixture','--expected','1',
                    '--sha256',hashlib.sha256(path.read_bytes()).hexdigest()],cwd=root,check=True)
    ranked=json.load(client.open(base+'/api/v1/selection',timeout=8))['ranking_source']
    assert ranked['total']==ranked['eligible']==1 and ranked['items'][0]['item_id']==row['item_id']
    (root/'selection/catalog/sitewide-ranking.sqlite').unlink()
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as reader:
    reader.settimeout(8)
    reader.connect("/run/ydisks-selection-browser.sock")
    reader.sendall(b'{"owner":"1","mode":"detail_batch","ids":[]}')
    reader.shutdown(socket.SHUT_WR)
    with reader.makefile("rb") as reply:
        assert json.load(reply)["error"] == "没有可用账号"
print("Dashboard, SQLite, first-run admin, selection API and empty account check passed")
