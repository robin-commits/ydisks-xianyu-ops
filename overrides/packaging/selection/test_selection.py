import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import datetime as dt
from uuid import uuid4
import market
import service

class SelectionTests(unittest.TestCase):

    def test_default_price_range_and_saved_override(self):
        defaults = market.strategy({})
        self.assertEqual((defaults['minimum'], defaults['maximum']), ('0.5', '5'))
        explicit = market.strategy({'minimum': '1.50', 'maximum': ''})
        self.assertEqual((explicit['minimum'], explicit['maximum']), ('1.50', ''))

    def test_virtual_heat_order_and_missing_values(self):
        base = dict(title='电子版 PDF 图纸', description='百度网盘发货，不发实物', price='1', status='在线', price_kind='fixed')
        def row(item, wants, collections, views, **extra):
            return {**base, 'item_id':str(item), 'want_count':wants, 'collect_count':collections, 'browse_count':views, **extra}
        rows = [row(1,4,9,90), row(2,5,0,1), row(3,4,9,91), row(4,4,8,999), row(5,None,999,999),
                row(6,500,50,500, title='拼豆材料包，附赠 PDF'), row(7,99,9,999,price='6'),row(8,0,None,0),
                row(9,999,999,999,title='纸质版教程，附送电子资料'), row(10,None,None,None)]
        self.assertEqual([r['item_id'] for r in market.rank(rows,market.DEFAULT)], ['2','3','1','4','8','5'])
        self.assertEqual(market.rank(rows,dict(market.DEFAULT,sort='collect_count'))[0]['item_id'], '5')
        self.assertIsNone(market.count('2万+'))
        self.assertEqual(market.count('0'),0)


    def test_share_detail_enrichment_requires_exact_same_item_metrics(self):
        labels=[dict(propertyText=name,text=value) for name,value in
                [('收藏数','1,024'),('想要人数','7'),('浏览次数','2万+'),('浏览次数','88'),('浏览量','89')]]
        raw={'data':{'itemDO':{'itemId':'100001','itemLabelExtList':labels}}}
        detail=dict(want_count=0,collect_count='',browse_count=None)
        self.assertEqual(market.fill_detail_metrics(dict(detail),raw,'100002'),detail)
        self.assertEqual(market.fill_detail_metrics(dict(detail),raw,'100001'),dict(detail,collect_count=1024))

    def test_partial_import_records_real_time_zero_and_missing_value(self):
        raw=dict(item_id='100001',seller_id='200002',title='测试资源',description='聊天交付',
                 price='6',status='在线',price_kind='fixed',want_count='0',collect_count='',browse_count='1,002')
        with tempfile.TemporaryDirectory() as folder,patch.object(service,'DATABASE',str(Path(folder)/'selection.db')):
            service.setup()
            job=dict(uid=1,kind='import',args=service.json.dumps({'text':'https://www.goofish.com/item?id=100001'}))
            with patch.object(service,'read_platform',return_value=('selected',raw)) as read,patch.object(service.time,'time',return_value=1796810406):
                message,status=service.run_job(job)
                read.assert_called_once()
            self.assertEqual(status,'partial')
            self.assertIn('收藏',message)
            with service.db() as c:
                saved=service.state(c,1)['imports'][0]
                self.assertEqual((saved['detail_checked_at'],saved['want_count'],saved['collect_count'],saved['browse_count']),
                                 (1796810406,0,None,1002))

    def test_offer_must_be_a_deliverable_file(self):
        for title in ('网盘会员激活码', '虚拟商品 自动发货', '在线视频课程 仅限在线观看',
                      '纸质书附送 PDF', '会员充值 网盘分享', '无网盘链接 自动发货'):
            self.assertIsNone(market.file_evidence(dict(title=title)), title)
        for title in ('可打印 PDF 图纸', '本套配方网盘发货', 'PS 调色源文件'):
            self.assertTrue(market.file_evidence(dict(title=title)), title)

    def test_link(self):
        self.assertEqual(market.resolve('看这里 https://www.goofish.com/item?id=12345678 复制'), '12345678')
        with self.assertRaises(ValueError):market.resolve('https://www.goofish.com.evil.invalid/item?id=999999')
    def test_publication_result_matches_owner_and_target(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            main = Path(folder)/'main.db'
            with sqlite3.connect(main) as c:
                c.executescript("""
                  CREATE TABLE item_publish_batches(id,user_id,total_count,status);
                  CREATE TABLE item_publish_batch_rows(batch_id,cookie_id,status,item_id,error_message,failure_kind);
                  INSERT INTO item_publish_batches VALUES('batch_one',1,1,'failed');
                  INSERT INTO item_publish_batch_rows VALUES('batch_one','123','failed','','图片上传失败','publish');
                """)
            with patch.object(service,'DATABASE',str(Path(folder)/'sel.db')), patch.object(service,'PUBLISH_DATABASE',main.as_uri()+'?mode=ro'):
                service.setup()
                with service.db() as c:
                    c.executemany('INSERT INTO listings VALUES(?,?,?,?)',[(1,'11','123','batch_one'),(1,'12','456','batch_one'),(2,'11','123','batch_one')])
                    own = service.listing_results(c,1)
                    self.assertEqual(own[0]['error_message'],'图片上传失败')
                    self.assertNotIn('error_message',own[1])
                    self.assertNotIn('error_message',service.listing_results(c,2)[0])

    def test_import_has_independent_slot_and_worker_priority(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(service,'DATABASE',str(Path(folder)/'selection.db')):
            service.setup()
            with service.db() as conn:
                service.enqueue(conn,1,'sample',{})
                current=service.claim_job(conn)
                self.assertEqual(current['kind'],'sample')
                service.enqueue(conn,1,'review_heat',{},'scheduled review')
                service.action(conn,1,dict(action='import',text='https://www.goofish.com/item?id=100001'))
                with self.assertRaises(ValueError):
                    service.action(conn,1,dict(action='import',text='https://www.goofish.com/item?id=100002'))
                with self.assertRaises(ValueError):
                    service.enqueue(conn,1,'sample',{})
                board=service.state(conn,1)
                self.assertEqual(board['active_job']['kind'],'sample')
                self.assertEqual(board['active_import']['state'],'queued')
                self.assertIsNone(service.state(conn,2)['active_import'])
                conn.execute("UPDATE jobs SET state='done' WHERE id=?",(current['id'],))
                imported=service.claim_job(conn)
                self.assertEqual(imported['kind'],'import')
                conn.execute("UPDATE jobs SET state='done' WHERE id=?",(imported['id'],))
                self.assertEqual(service.claim_job(conn)['kind'],'review_heat')
                conn.execute("UPDATE jobs SET state='done'")
                self.assertIsNone(service.claim_job(conn))

    def test_existing_queue_index_migrates_and_import_survives_recent_jobs_limit(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(service,'DATABASE',str(Path(folder)/'selection.db')):
            service.setup()
            with service.db() as conn:
                conn.execute('DROP INDEX jobs_active')
                conn.execute("CREATE UNIQUE INDEX jobs_active ON jobs(uid) WHERE state IN ('queued','running') AND slot IS NULL")
                service.enqueue(conn,1,'review_heat',{})
            service.setup()
            service.setup()
            with service.db() as conn:
                service.action(conn,1,dict(action='import',text='https://www.goofish.com/item?id=100001'))
                for index in range(6):
                    service.enqueue(conn,1,'sample',{},'scheduled '+str(index))
                board=service.state(conn,1)
                self.assertFalse(any(job['kind']=='import' for job in board['jobs']))
                self.assertEqual(board['active_import']['kind'],'import')
                service.action(conn,2,dict(action='import',text='https://www.goofish.com/item?id=100001'))

    def test_queue_binding_scope(self):
        with tempfile.TemporaryDirectory() as t,patch.object(service,'DATABASE',str(Path(t)/'state.sqlite')):
            service.setup()
            with service.db() as db:
                opts=dict(market.DEFAULT,weekdays=[0])
                service.action(db,1,dict(action='save',options=opts))
                now=dt.datetime(2026,12,7,9,0,tzinfo=service.SHANGHAI)
                service.schedule(db,now);service.schedule(db,now)
                self.assertEqual(len(service.state(db,1)['jobs']),1)
                self.assertEqual(service.state(db,2)['jobs'],[])
                service.upsert(db,1,{'item_id':'1234567'},True)
                src=dict(action='bind',item='1234567',target='123',batch='batch_one')
                self.assertEqual(service.action(db,1,src),{'batch':'batch_one'})
                self.assertEqual(service.action(db,1,{**src,'batch':'batch_two'}),{'batch':'batch_one'})
                with self.assertRaises(ValueError):service.action(db,2,src)

    def test_independent_schedules_at_same_minute(self):
        from uuid import uuid4
        first, second = str(uuid4()), str(uuid4())
        opts = dict(market.DEFAULT, weekdays=[0], at='10:15')
        monday = dt.datetime(2026, 12, 7, 10, 15, tzinfo=service.SHANGHAI)
        with tempfile.TemporaryDirectory() as temp, patch.object(service, 'DATABASE', str(Path(temp)/'selection.db')):
            service.setup()
            with service.db() as conn:
                for task, price in [(first,'5'), (second,'15'), (second,'15')]:
                    service.action(conn,1,dict(action='create_schedule',id=task, options=dict(opts, maximum=price)))
                service.action(conn,1,dict(action='save_defaults',options=dict(opts,minimum='3')))
                self.assertEqual(len(service.state(conn,1)['schedules']), 2)
                service.schedule(conn,monday)
                service.schedule(conn,monday)
                jobs=list(conn.execute('SELECT args FROM jobs ORDER BY id'))
                self.assertEqual([service.json.loads(j[0])['maximum'] for j in jobs], ['5','15'])
                with self.assertRaises(ValueError):
                    service.action(conn,2,dict(action='toggle_schedule',id=first,enabled=False))
                service.action(conn,1,dict(action='toggle_schedule',id=first,enabled=False))
                service.action(conn,1,dict(action='edit_schedule',id=second,options=dict(opts,at='10:16')))
                service.schedule(conn,monday+dt.timedelta(days=7))
                self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],2)
                service.schedule(conn,monday+dt.timedelta(minutes=1))
                self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],3)
                service.action(conn,1,dict(action='delete_schedule',id=second))
                service.action(conn,1,dict(action='toggle_schedule',id=first,enabled=True))
                self.assertEqual([r['id'] for r in service.state(conn,1)['schedules']], [first])

    def test_delayed_collection_keeps_scheduled_slot_and_respects_one_hour_limit(self):
        monday=dt.datetime(2026,12,7,10,15,tzinfo=service.SHANGHAI)
        delayed,expired=str(uuid4()),str(uuid4())
        with tempfile.TemporaryDirectory() as folder,patch.object(service,'DATABASE',str(Path(folder)/'selection.db')):
            service.setup()
            with service.db() as conn:
                opts=dict(market.DEFAULT,weekdays=[0],at='10:15',scope='sample')
                service.action(conn,1,dict(action='create_schedule',id=delayed,options=opts))
                service.action(conn,2,dict(action='create_schedule',id=expired,options=opts))
                # 平台暂停期间不入队，解除后在一小时内补入队。
                with patch.object(service,'pause_info',return_value={'until':1}):
                    service.schedule(conn,monday)
                self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],0)
                service.action(conn,2,dict(action='toggle_schedule',id=expired,enabled=False))
                service.schedule(conn,monday+dt.timedelta(minutes=5))
                service.schedule(conn,monday+dt.timedelta(minutes=6))
                jobs=conn.execute('SELECT uid,slot FROM jobs').fetchall()
                self.assertEqual([(row['uid'],row['slot']) for row in jobs],[(1,f'sample {delayed} 2026-12-07 10:15')])
                service.action(conn,2,dict(action='toggle_schedule',id=expired,enabled=True))
                service.schedule(conn,monday+dt.timedelta(hours=1))
                self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
                # 排期前和不匹配的星期均不补执行。
                service.schedule(conn,monday-dt.timedelta(days=7,seconds=1))
                service.schedule(conn,monday+dt.timedelta(days=1,minutes=5))
                self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
                service.schedule(conn,monday+dt.timedelta(days=7,minutes=59))
                self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],3)

    def test_old_schedule_migrated_once(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(service,'DATABASE',str(Path(temp)/'old.db')):
            old=dict(market.DEFAULT,weekdays=[2],at='12:15',minimum='',maximum='')
            with service.db() as conn:
                conn.execute('CREATE TABLE config(uid INTEGER PRIMARY KEY,options TEXT NOT NULL)')
                conn.execute('INSERT INTO config VALUES(?,?)',(1,service.json.dumps(old)))
            service.setup()
            with service.db() as conn:
                board=service.state(conn,1)
                self.assertEqual(board['schedules'][0]['options'],old)
                self.assertEqual(board['options']['maximum'],'5')
                service.action(conn,1,dict(action='delete_schedule',id='legacy'))
            service.setup()
            with service.db() as conn:self.assertEqual(service.state(conn,1)['schedules'],[])
