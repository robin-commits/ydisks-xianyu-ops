"""在内存中复现云端商品同步的软删除、清理与手动操作。"""
import sqlite3
import unittest
from pathlib import Path


def script(name):
    return Path(__file__).with_name(name+'.sql').read_text()


class PublishedCatalogTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA recursive_triggers=ON;
            CREATE TABLE cookies(id TEXT PRIMARY KEY,user_id INTEGER,auto_relist INTEGER);
            CREATE TABLE item_info(id INTEGER PRIMARY KEY,cookie_id TEXT,item_id TEXT,
              item_detail TEXT,platform_off_shelf INTEGER DEFAULT 0,deleted_at TEXT,updated_at TEXT);
            CREATE TABLE item_publish_batches(id TEXT PRIMARY KEY,user_id INTEGER);
            CREATE TABLE item_publish_batch_rows(batch_id TEXT,cookie_id TEXT,item_id TEXT,status TEXT);
            CREATE TABLE automation_rules(cookie_id TEXT,item_id TEXT,enabled INTEGER);
            INSERT INTO cookies VALUES('a',1,1),('b',2,1);
            INSERT INTO item_publish_batches VALUES('good',1),('foreign',2);
            INSERT INTO item_publish_batch_rows VALUES('good','a','101','success'),
              ('good','a','102','failed'),('foreign','a','103','success'),('good','b','104','success');
            INSERT INTO item_info(cookie_id,item_id,item_detail) VALUES
              ('a','101','{bad'),('b','101',NULL),('a','102',NULL),('a','103',NULL),('a','104',NULL),
              ('a','105','{"item_status":0,"web_url":"https://www.goofish.com/item?id=105"}'),
              ('a','106','{"item_status":0,"web_url":"https://www.goofish.com/item?id=105"}');
            INSERT INTO automation_rules VALUES('a','101',1),('a','105',0);
        """)
        self.db.executescript(script('install'))
        self.db.executescript(script('protect_published'))

    def sync(self):
        self.db.executescript("""
            UPDATE item_info SET deleted_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
             WHERE platform_off_shelf=0 AND deleted_at IS NULL;
            UPDATE automation_rules SET enabled=0 WHERE NOT EXISTS
             (SELECT 1 FROM item_info i WHERE i.cookie_id=automation_rules.cookie_id
               AND i.item_id=automation_rules.item_id AND i.deleted_at IS NULL AND i.platform_off_shelf=1);
        """)

    def test_scope_and_rules(self):
        self.sync()
        self.sync()
        active = self.db.execute('SELECT cookie_id,item_id,platform_off_shelf FROM item_info WHERE deleted_at IS NULL ORDER BY id')
        self.assertEqual(active.fetchall(),[('a','101',1),('a','105',1)])
        self.assertEqual(self.db.execute('SELECT enabled FROM automation_rules ORDER BY item_id').fetchall(),[(1,),(0,)])
        self.assertEqual(self.db.execute('SELECT count(*) FROM ydisks_sale_hold').fetchone(),(0,))
        self.db.execute("UPDATE item_info SET platform_off_shelf=0 WHERE cookie_id='a' AND item_id='101'")
        self.assertEqual(self.db.execute('SELECT count(*) FROM item_info WHERE deleted_at IS NULL AND platform_off_shelf=0').fetchone(),(1,))

    def test_explicit_removal_is_respected(self):
        self.db.execute("UPDATE item_info SET platform_off_shelf=1 WHERE cookie_id='a' AND item_id='101'")
        self.db.execute("UPDATE item_info SET deleted_at='manual' WHERE cookie_id='a' AND item_id='101'")
        self.sync()
        self.assertEqual(self.db.execute("SELECT deleted_at FROM item_info WHERE cookie_id='a' AND item_id='101'").fetchone(),('manual',))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ydisks_sale_hold").fetchone(),(1,))

    def test_rollback_removes_only_new_guard(self):
        self.db.executescript(script('unprotect_published'))
        self.sync()
        self.assertEqual(self.db.execute("SELECT count(*) FROM item_info WHERE deleted_at IS NULL").fetchone(),(0,))
        self.assertEqual(self.db.execute("SELECT sum(enabled) FROM ydisks_sale_policy").fetchone(),(2,))
