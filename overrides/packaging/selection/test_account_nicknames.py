"""账号卡片只能获取当前登录用户已同步的闲鱼昵称。"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import service


class AccountNicknameTest(unittest.TestCase):
    def test_nicknames_from_authenticated_owner_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'profiles.db'
            with closing(sqlite3.connect(path)) as profiles:
                profiles.execute('CREATE TABLE cookies (id TEXT,user_id INTEGER,nickname TEXT,remark TEXT)')
                profiles.executemany('INSERT INTO cookies VALUES(?,?,?,?)', [
                    ('a', 1, ' 海风与山 ', '工作号'), ('b', 1, None, '备用号'), ('c', 2, '他人昵称', '')])
                profiles.commit()
            with patch.object(service, 'PUBLISH_DATABASE', path.as_uri() + '?mode=ro'):
                body = {'action': 'account_nicknames', 'uid': 2, 'user_id': 2}
                rows = service.action(None, 1, body)['nicknames']
                self.assertCountEqual(rows, [{'id': 'a', 'nickname': '海风与山'}, {'id': 'b', 'nickname': ''}])
                self.assertEqual(service.action(None, 3, body), {'nicknames': []})

    def test_sale_switch_is_scoped_and_paused_accounts_can_reenable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'profiles.db'
            with closing(sqlite3.connect(path)) as c:
                c.executescript("""CREATE TABLE cookies(id,user_id,nickname);
                  CREATE TABLE ydisks_sale_policy(account,owner,enabled,blocked);
                  INSERT INTO cookies VALUES('a',1,'甲'),('b',1,'乙'),('c',2,'丙');
                  INSERT INTO ydisks_sale_policy VALUES('a',1,1,''),('b',1,1,'risk'),('c',2,1,'');""")
            with patch.object(service,'PUBLISH_DATABASE',path.as_uri()+'?mode=ro'):
                rows=service.action(None,1,dict(action='account_nicknames',uid=2))['nicknames']
                self.assertEqual({r['id']:r['auto_relist'] for r in rows},{'a':True,'b':False})
