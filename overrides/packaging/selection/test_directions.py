import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import heat_history
import directions
import service
import trials
from test_heat_history import item


class MaterialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.main = Path(folder.name)/'orders.db'
        for name, path in [('DATABASE',str(Path(folder.name)/'sel.db')),('PUBLISH_DATABASE',self.main.as_uri()+'?mode=ro')]:
            override = patch.object(service,name,path)
            override.start()
            self.addCleanup(override.stop)
        service.setup()
        self.now = int(time.time())
        self.title = '幼儿园毕业纪念册模板 PDF'

    def sample(self,conn,n,seller,delta,price='3',title=None,uid=1):
        product = item(n,title=title or self.title,seller_id=str(seller),price=price)
        service.upsert(conn,uid,product,False)
        if delta is not None:
            heat_history.observe(conn,uid,product,self.now-3*heat_history.DAY,'detail')
        heat_history.observe(conn,uid,dict(product,want_count=10+(delta or 0)),self.now,'detail')
        return product

    def test_independent_sellers_price_missing_and_signed_samples(self):
        with service.db() as c:
            self.sample(c,100001,11,3); self.sample(c,100002,11,8,title='幼儿园毕业相册模板 PDF')
            self.sample(c,100003,22,2); self.sample(c,100004,33,-4)
            self.sample(c,100005,44,None); self.sample(c,100006,55,120,'6')
            self.sample(c,100007,55,120,title='远程安装服务 PDF')
            self.sample(c,100008,66,4,title='拼豆图纸 PDF')
            self.sample(c,100009,77,40,uid=2)
            b=service.state(c,1)['heat_history']['directions']
            self.assertEqual((b['ranked'][0]['sellers'],b['ranked'][0]['samples'],b['ranked'][0]['delta']),(2,4,9))
            self.assertEqual((b['leads'][0]['name'],b['missing']),('拼豆图纸',1))
            self.assertFalse(service.state(c,2)['heat_history']['directions']['ranked'])
            self.assertIsNone(directions.purpose('通用模板 PDF'))
            self.assertEqual(directions.purpose('宠物喂养打卡表 PDF'),'宠物喂养打卡表')

    def test_verified_sources_cost_and_paid_window(self):
        with service.db() as c:
            chosen=self.sample(c,100001,11,6);self.sample(c,100002,22,7)
            service.save_board(c,1,{'sort':'want_count'},[chosen])
            bind=dict(action='bind',item='100001',target='123',batch='batch_first',source='rising',rank=4)
            service.action(c,1,bind)
            service.action(c,1,dict(bind,batch='batch_retry',source='wanted'))
            self.assertEqual(c.execute('SELECT source FROM selection_trials').fetchone()[0],'rising')
            service.action(c,1,dict(bind,target='456',batch='batch_second',source='wanted'))
            service.action(c,1,dict(bind,target='789',batch='batch_ordinary',source=None))
            self.assertEqual(c.execute('SELECT count(*) FROM selection_trials').fetchone()[0],3)
            with self.assertRaises(ValueError):trials.save_cost(c,2,'batch_first','1')
            with self.assertRaises(ValueError):trials.save_cost(c,1,'batch_first','0.003')
            trials.save_cost(c,1,'batch_first','0.50')
        with sqlite3.connect(self.main) as c:
            c.executescript("""
            CREATE TABLE cookies(id,user_id);INSERT INTO cookies VALUES('123',1),('456',1);
            CREATE TABLE item_publish_batches(id,user_id,total_count);INSERT INTO item_publish_batches VALUES('batch_first',1,1),('batch_second',1,1);
            CREATE TABLE item_publish_batch_rows(batch_id,cookie_id,status,item_id,title,price,updated_at);
            INSERT INTO item_publish_batch_rows VALUES('batch_first','123','success','200001','资料','3','2025-01-01 00:00:00'),('batch_second','456','success','200001','资料','3','2025-01-01 00:00:00');
            CREATE TABLE orders(cookie_id,item_id,order_id,amount,paid_at,created_at,deleted_at,order_status);
            INSERT INTO orders VALUES('123','200001','a','3','2025-01-02T00:00:00Z','2025-01-02',NULL,'completed'),('123','200001','b','3','2025-01-08T00:00:00Z','2025-01-08',NULL,'completed'),('123','200001','c','3','','2025-01-02',NULL,'pending_payment');
            CREATE TABLE seller_refunds(cookie_id,order_id,cents);INSERT INTO seller_refunds VALUES('123','a',100),('456','a',250);
            """)
        with service.db() as c:
            first,second=trials.report(c,1,service.PUBLISH_DATABASE,self.now)
            self.assertEqual(first['snapshot']['rank'],4)
            self.assertEqual(first['snapshot']['want_count'],10)
            self.assertEqual([trials.report(c,1,service.PUBLISH_DATABASE,self.now,d)[0]['paid']
                              for d in (1,3,7,30)],[0,1,1,2])
            for days in (0,2,True,'7',None):
                with self.assertRaises(ValueError):
                    service.action(c,1,dict(action='trial_report',days=days))
            self.assertEqual((first['mature'],first['paid'],first['refunds'],first['net']),(True,1,100,150))
            self.assertEqual((second['paid'],second['cost'],second['net']),(0,None,None))
            self.assertEqual(trials.report(c,2,service.PUBLISH_DATABASE,self.now),[])
        with sqlite3.connect(self.main) as c:
            c.execute("INSERT INTO orders VALUES('123','200001','unknown','3','','2025-01-04',NULL,'paid')")
        with service.db() as c:
            first=trials.report(c,1,service.PUBLISH_DATABASE,self.now)[0]
            self.assertEqual((first['uncertain'],first['net']),(1,None))

    def test_backfill_never_guesses_or_overwrites_origin_and_cost(self):
        with service.db() as conn:
            conn.execute("INSERT INTO listings VALUES(1,'100010','123','batch_old')")
            for n,source in enumerate(trials.SOURCES):
                key=str(500000+n)
                self.sample(conn,int(key),10,1)
                service.action(conn,1,dict(action='bind',item=key,target='123',batch='batch_'+key,
                                           rank=n+1,source=source))
            trials.save_cost(conn,1,'batch_500000','0.75')
        service.setup()
        service.setup()
        with service.db() as conn:
            legacy=conn.execute("SELECT source,snapshot FROM selection_trials WHERE batch='batch_old'").fetchone()
            self.assertEqual(tuple(legacy),('legacy',None))
            self.assertEqual(conn.execute('SELECT count(*) FROM selection_trials').fetchone()[0],len(trials.SOURCES)+1)
            self.assertEqual(tuple(conn.execute("SELECT source,cost_cents FROM selection_trials WHERE batch='batch_500000'").fetchone()),('today',75))
