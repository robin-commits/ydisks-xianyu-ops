"""累计升温和失败选品移除均只操作当前用户的本地数据。"""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import heat_history as hist
import service
from test_heat_history import item


class SelectionHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        db = Path(folder.name)
        for name,path in [('DATABASE',str(db/'selection')),('PUBLISH_DATABASE',(db/'main').as_uri()+'?mode=ro')]:
            mock = patch.object(service,name,path)
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()
        self.now = int(time.time())
        self.main = sqlite3.connect(db/'main')
        self.addCleanup(self.main.close)
        self.main.executescript("""
            CREATE TABLE item_publish_batches(id,user_id,total_count,status);
            CREATE TABLE item_publish_batch_rows(batch_id,cookie_id,status,item_id,error_message,failure_kind);
            INSERT INTO item_publish_batches VALUES('batch_one',1,1,'failed');
            INSERT INTO item_publish_batch_rows VALUES('batch_one','123','failed','','待核对','uncertain_remote');
        """)
        self.request = dict(action='remove_failed_product',item='100001',target='123',batch='batch_one')

    def save(self,c,at,uid=1,n=100001,imported=False,current=False,**kwargs):
        with patch.object(service.time,'time',return_value=at):
            service.store_reading(c,uid,item(n,**kwargs),at,'分享导入' if imported else '首页采集',
                                  service.DEFAULT,imported,current)

    def test_entry_and_day_have_distinct_baselines(self):
        with service.db() as c:
            first=self.now-(5*86400+17*3600+12*60+6)
            self.save(c,first,want_count=96,collect_count=33,browse_count=1255)
            self.save(c,self.now-86400-401,want_count=123,collect_count=43,browse_count=1610)
            self.save(c,self.now,imported=True,want_count=132,collect_count=45,browse_count=1704)
            data=hist.state(c,1,self.now)
            day=data['windows']['1'][0]['change']
            entry=data['entry_rows'][0]['change']
            self.assertEqual([day[k]['delta'] for k in hist.HEAT_METRICS],[9,2,94])
            self.assertEqual([entry[k]['delta'] for k in hist.HEAT_METRICS],[36,12,449])
            self.assertEqual(entry['want_count']['from'],first)
            self.assertEqual(data['history_ids']['entry'],['100001'])

    def test_retention_missing_metrics_old_source_and_owner(self):
        with service.db() as c:
            start=self.now-85*hist.DAY
            self.save(c,start,want_count=0,collect_count=None)
            hist.observe(c,1,item(want_count=1000),start-10,'detail')
            self.save(c,start+10,want_count=2,collect_count=3)
            self.save(c,start+15,want_count=4)
            self.save(c,self.now,want_count=6,collect_count=1,browse_count=None)
            self.save(c,start-1,uid=2,want_count=99)
            hist.prune_samples(c,1,self.now-30*hist.DAY)
            self.assertEqual([r[0] for r in c.execute('SELECT at FROM heat_samples WHERE uid=1 ORDER BY at')],[start,start+10,self.now])
            self.assertEqual(c.execute('SELECT count(*) FROM heat_samples WHERE uid=2').fetchone()[0],1)
            data=hist.state(c,1,self.now)
            self.assertFalse(data['windows']['7'][0]['change'])
            delta=data['entry_rows'][0]['change']
            self.assertEqual(delta['want_count'],{'from':start,'to':self.now,'delta':6})
            self.assertEqual(delta['collect_count'],{'from':start+10,'to':self.now,'delta':-2})
            self.assertNotIn('browse_count',delta)
            c.execute('UPDATE products SET collected_at=NULL WHERE uid=1')
            self.assertFalse(hist.state(c,1,self.now)['entry_rows'][0]['change'])

    def test_entry_order_unknown_single_and_unavailable(self):
        with service.db() as c:
            for n in range(100001,100006):
                self.save(c,self.now-hist.DAY,n=n,want_count=10)
                if n!=100004:self.save(c,self.now,n=n,want_count={100001:8,100002:10,100003:11,100005:99}[n])
            c.execute("UPDATE heat_entities SET available=0 WHERE item='100005'")
            data=hist.state(c,1,self.now)
            self.assertEqual(data['history_ids']['entry'],['100003','100002','100001','100004','100005'])
            self.assertEqual(data['window_counts']['entry'],dict(total=5,comparable=3,rising=1))
            self.assertFalse(data['entry_rows'][-1]['change'])

    def bind(self,c):
        self.save(c,self.now,imported=True)
        self.save(c,self.now,uid=2)
        service.action(c,1,dict(self.request,action='bind'))
        service.action(c,1,dict(self.request,action='bind',target='456',batch='batch_other'))

    def test_remove_unknown_failure_is_local_persistent_idempotent_and_can_reimport(self):
        with service.db() as c:
            self.bind(c)
            for _ in range(2):self.assertTrue(service.action(c,1,self.request)['ok'])
            self.save(c,self.now+10)
            self.assertEqual(service.sample_board.history(c,1,1)['total'],0)
            self.assertEqual(service.sample_board.history(c,2,1)['total'],1)
            c.execute('UPDATE collection_history SET current=1 WHERE uid=1')
            self.assertFalse(service.sample_board.board(c,1,service.DEFAULT)['items'])
            c.execute('UPDATE collection_history SET current=0 WHERE uid=1')
        service.setup()
        with service.db() as c:
            data=service.state(c,1)
            self.assertEqual((data['history_total'],len(data['imports']),data['heat_history']['review_count']),(0,0,0))
            self.assertFalse(data['heat_history']['watched'])
            self.assertFalse(data['heat_history']['entry_rows'])
            self.assertFalse(data['heat_history']['history_ids']['1'])
            self.assertEqual(len(data['listings']),2)
            self.assertEqual(c.execute('SELECT count(*) FROM selection_trials').fetchone()[0],2)
            self.assertEqual(c.execute('SELECT count(*) FROM heat_samples WHERE uid=1').fetchone()[0],2)
            for action in ['bind','material_product','sitewide_product','heat_watch']:
                with self.assertRaises(ValueError):service.action(c,1,dict(self.request,action=action,selected=True))
            self.save(c,self.now+20,imported=True)
            self.assertEqual(service.sample_board.history(c,1,1)['total'],1)
            self.assertEqual(service.action(c,1,dict(self.request,action='bind',batch='batch_new'))['batch'],'batch_one')
            self.assertEqual(self.main.execute('SELECT status FROM item_publish_batches').fetchone()[0],'failed')

    def test_reject_changed_target_status_and_forged_requests(self):
        with service.db() as c:
            self.bind(c)
            for uid,changes in [(1,dict(item=[])),(1,dict(target='456')),(1,dict(batch='batch_new')),(2,{})]:
                with self.assertRaises(ValueError):service.action(c,uid,dict(self.request,**changes))
            for sql in ["UPDATE item_publish_batches SET status='running'",
                        "UPDATE item_publish_batches SET user_id=2",
                        "UPDATE item_publish_batch_rows SET cookie_id='987'",
                        "UPDATE item_publish_batch_rows SET status='success'",
                        "UPDATE item_publish_batch_rows SET item_id='123456'",
                        "INSERT INTO item_publish_batch_rows SELECT * FROM item_publish_batch_rows"]:
                with self.subTest(sql=sql):
                    self.main.execute(sql)
                    self.main.commit()
                    with self.assertRaises(ValueError):service.action(c,1,self.request)
                    self.main.executescript("""UPDATE item_publish_batches SET status='failed',user_id=1;
                        UPDATE item_publish_batch_rows SET cookie_id='123',status='failed',item_id='';""")
            self.assertEqual(service.sample_board.history(c,1,1)['total'],1)
            self.assertEqual(c.execute('SELECT count(*) FROM selection_removed').fetchone()[0],0)

    def test_existing_view_upgrade_and_payload(self):
        with service.db() as c:
            c.executescript('DROP VIEW sample_visible_history; CREATE VIEW sample_visible_history AS SELECT * FROM collection_history;')
        service.setup()
        with service.db() as c:
            self.bind(c)
            service.action(c,1,self.request)
            self.assertEqual(service.sample_board.history(c,1,1)['total'],0)
        heat=dict(history_ids={'entry':['100001']},entry_rows=[{'item':'100001'}],rising_windows={'1':['a'*(2<<20)]})
        encoded=service.encode_response(dict(heat_history=heat))
        self.assertLess(len(encoded),2<<20)
        self.assertEqual(json.loads(encoded)['heat_history']['entry_rows'],heat['entry_rows'])
        self.assertIn('rising_windows',json.loads(service.encode_response(dict(heat_history=dict(heat,rising_windows={}))))['heat_history'])
