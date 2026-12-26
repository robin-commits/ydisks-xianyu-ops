"""保护成功发布的来源，同时保留未发布商品的淘汰顺序。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sample_board
import service
from test_heat_history import item


class PublishedHistoryTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder=Path(directory.name)
        for name,value in [('DATABASE',str(folder/'selection')),('PUBLISH_DATABASE',(folder/'main').as_uri()+'?mode=ro')]:
            mock=patch.object(service,name,value)
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()
        with sqlite3.connect(folder/'main') as publisher:
            publisher.executescript("""
                CREATE TABLE item_publish_batches(id,user_id,total_count,status);
                CREATE TABLE item_publish_batch_rows(batch_id,cookie_id,status,item_id,error_message,failure_kind);
                INSERT INTO item_publish_batches VALUES ('s',1,1,'success'),('f',1,1,'failed'),('x',2,1,'success');
                INSERT INTO item_publish_batch_rows VALUES ('s','A','success','9123','',''),
                    ('f','B','failed','','',''), ('x','A','success','9134','','');
            """)
        publisher.close()
        with service.db() as c, patch.object(service.time,'time',return_value=1700000000):
            for n in range(100001,100006):
                service.store_reading(c,1,item(n),1700000000+n,'首页采集',service.DEFAULT)
            c.executemany('INSERT INTO listings VALUES(1,?,?,?)',[
                ('100001','A','s'),('100001','B','f'),('100002','B','f'),('100003','A','x'),('100004','B','s')])

    def test_limit_and_user_scope(self):
        with service.db() as c, patch.object(sample_board,'HISTORY_LIMIT',1):
            self.assertEqual(service.protected_history(c,1),{'100001'})
            sample_board.prune_history(c,1,1800000000,service.protected_history)
            self.assertCountEqual([r['item_id'] for r in sample_board.history(c,1,1)['items']],['100005','100001'])
            self.assertEqual(c.execute('SELECT count(*) FROM listings').fetchone()[0],5)
            self.assertEqual(c.execute("SELECT count(*) FROM heat_samples WHERE item='100001'").fetchone()[0],1)

    def test_no_cleanup_during_outage(self):
        with service.db() as c, patch.object(service,'listing_results',side_effect=sqlite3.OperationalError()):
            sample_board.discard(c,1,'100001',service.protected_history)
            self.assertEqual(sample_board.history(c,1,1)['total'],5)

    def test_duplicate_marker_excludes_success_only(self):
        with service.db() as c:
            c.execute('UPDATE collection_history SET current=1')
            candidates=[({'item_id':key},'100005') for key in ('100001','100002')]
            with patch.object(sample_board,'distinct_details',return_value=candidates):
                sample_board.reconcile_current(c,1,service.DEFAULT,service.protected_history)
            self.assertEqual([r[0] for r in c.execute('SELECT item FROM sample_duplicates')],['100002'])
            sample_board.discard(c,1,'100001',service.protected_history)
            sample_board.discard(c,1,'100002',service.protected_history)
            self.assertEqual([r[0] for r in c.execute("SELECT item FROM collection_history WHERE item IN ('100001','100002')")],['100001'])
