"""用合成消息验证旧版 SQLite 兼容规则，覆盖异步回放和漏报风险。"""
import sqlite3
import unittest

from guard import trigger


class ChatBadgeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA recursive_triggers=ON;
            CREATE TABLE chat_sessions(cookie_id TEXT,chat_id TEXT,last_message_at INTEGER,
                last_message TEXT, unread_count INTEGER,messages_cleared_at INTEGER,
                PRIMARY KEY(cookie_id,chat_id));
            CREATE TABLE chat_messages(cookie_id TEXT,chat_id TEXT,sent_at INTEGER,
                content TEXT,direction TEXT,message_type TEXT,read_status INTEGER,read_at INTEGER);
            INSERT INTO chat_sessions VALUES('a','one',200,'[你已发货]',0,0),
                ('a','two',200,'[你已发货]',0,0),('b','one',200,'[你已发货]',0,0);
            INSERT INTO chat_messages VALUES
                ('a','one',100,'已付款','incoming','system',2,210),
                ('a','one',160,'已发送','outgoing','text',2,180),
                ('a','one',200,'[你已发货]','incoming','system',2,210);
        """)
        self.db.execute(trigger())

    def sync(self, count, expected, text='[你已发货]', stamp=200):
        self.db.execute("""UPDATE chat_sessions SET last_message=?,last_message_at=?,unread_count=?
            WHERE cookie_id='a' AND chat_id='one'""", (text,stamp,count))
        actual = self.db.execute("SELECT unread_count FROM chat_sessions WHERE cookie_id='a' AND chat_id='one'").fetchone()[0]
        self.assertEqual(actual,expected)

    def test_repeat_and_isolation(self):
        before = list(self.db.execute('SELECT * FROM chat_messages'))
        self.db.execute('UPDATE chat_sessions SET unread_count=2')
        self.assertEqual(list(self.db.execute('SELECT unread_count FROM chat_sessions ORDER BY cookie_id,chat_id')),[(0,),(2,),(2,)])
        for n in [1,2,1,2]:
            self.sync(n,0)
        self.assertEqual(before,list(self.db.execute('SELECT * FROM chat_messages')))

    def test_unread_buyer(self):
        for at in [180,200,210]:
            self.db.execute("INSERT INTO chat_messages VALUES('a','one',?,'新消息','incoming','text',0,0)",(at,))
            self.sync(1,1)
            self.db.execute("UPDATE chat_messages SET read_status=2,read_at=230 WHERE message_type='text'")
            self.sync(1,0)

    def test_insufficient_evidence(self):
        self.sync(1,1,stamp=201)
        self.sync(1,1,text='其他内容')
        self.sync(3,3)
        self.db.execute('UPDATE chat_sessions SET messages_cleared_at=100')
        self.sync(2,2)
        self.db.execute('UPDATE chat_messages SET read_at=0 WHERE sent_at=200')
        self.sync(1,1)


if __name__ == '__main__':
    unittest.main()
