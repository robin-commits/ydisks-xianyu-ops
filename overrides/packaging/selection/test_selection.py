import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import datetime as dt
import market
import service

class SelectionTests(unittest.TestCase):
    def test_keyword_allows_empty_directions(self):
        options = market.strategy({'keyword':'示例模板', 'topics':[]})
        self.assertEqual(options['topics'], list(market.CATEGORIES))
        with self.assertRaises(ValueError):
            market.strategy({'keyword':'  ', 'topics':[]})

    def test_default_price_range_and_saved_override(self):
        defaults = market.strategy({})
        self.assertEqual((defaults['minimum'], defaults['maximum']), ('0', '5'))
        explicit = market.strategy({'minimum': '1.50', 'maximum': ''})
        self.assertEqual((explicit['minimum'], explicit['maximum']), ('1.50', ''))

    def test_reuse_requires_matching_card_fresh_detail_and_exact_wants(self):
        card = dict(item_id='12345678', title='PDF 模板', price='¥2', seller_nick='卖家',
                    labels=[{'group':'r3', 'text':'18人想要'}])
        prior = dict(item_id='12345678', price='2', card_signature=market.card_signature(card),
                     want_count=14, collect_count=6, detail_checked_at=1000)
        reused = market.recently_checked(card, prior, 2799)
        self.assertEqual((reused['want_count'], reused['collect_count'],reused['detail_checked_at']), (18,6,1000))
        self.assertEqual(market.recently_checked(dict(card,labels=[]),prior,1100)['want_count'],14)
        self.assertEqual(market.recently_checked(dict(card,observed_at=900),prior,1100)['want_count'],14)
        for change in ({'price':'¥3'}, {'seller_nick':'另一个卖家'}, {'title':'另一套模板'}):
            self.assertIsNone(market.recently_checked(dict(card, **change), prior, 1100))
        self.assertIsNone(market.recently_checked(card, reused, 2800))
        self.assertIsNone(market.recently_checked(card, {}, 1100))

    def test_global_wants_can_select_twenty_from_one_topic(self):
        def card(number, text):
            return dict(item_id=str(1000000+number),price='1',labels=[dict(group='r3',text=text)])
        hot=[card(i,f'{1000+i}人想要') for i in range(25)]
        other=[card(25,'1人想要'),card(0,'1200人想要'),card(26,'1.2万人想要')]
        result=market.select_candidates([hot,other], 'want_count')
        self.assertEqual(len(result),20)
        self.assertEqual(result[0],other[-1])
        self.assertEqual(result[1],other[1])
        self.assertEqual(result[2],hot[24])
        self.assertEqual(result[-1],hot[7])
        self.assertNotIn(other[0],result)
        self.assertEqual(market.card_wants(other[-1]), -1)
        self.assertEqual(len(market.matching_cards(dict(result_kind='search',items=hot),market.DEFAULT)),25)

    def test_detail_batch_timeout_keeps_other_global_candidates(self):
        calls=[]
        def read(uid, mode, **kwargs):
            calls.append((mode, kwargs))
            if mode=='search_batch':
                return 'test', [[dict(item_id=str(1000000+i),price='1',labels=[]) for i in range(8)]]
            if kwargs['ids'][0]=='1000000':
                raise market.BatchTimeout('批次超时')
            return 'test',[dict(item_id=i, price='1',status='在线',price_kind='fixed',title='PDF 电子书',
                                want_count=1,collect_count=1,browse_count=1) for i in kwargs['ids']]
        with tempfile.TemporaryDirectory() as temp, patch.object(service,'DATABASE',str(Path(temp)/'test.db')):
            service.setup()
            with patch.object(service,'read_platform',side_effect=read):
                account,result=service.discover(1,dict(market.DEFAULT,topics=['电子书']),None)
        self.assertEqual((account,result['checked'],result['unavailable'],len(result['items'])),('test',8,5,3))
        self.assertEqual([len(v['ids']) for mode,v in calls if mode=='detail_batch'],[5,3])

    def test_virtual_heat_order_and_missing_values(self):
        base = dict(title='电子版 PDF 图纸', description='不发实物', price='1', status='在线', price_kind='fixed')
        def row(item, wants, collections, views, **extra):
            return {**base, 'item_id':str(item), 'want_count':wants, 'collect_count':collections, 'browse_count':views, **extra}
        rows = [row(1,4,9,90), row(2,5,0,1), row(3,4,9,91), row(4,4,8,999), row(5,None,999,999),
                row(6,500,50,500, title='拼豆材料包，附赠 PDF'), row(7,99,9,999,price='6'),row(8,0,None,0),
                row(9,999,999,999,title='纸质版教程，附送电子资料'), row(10,None,None,None)]
        self.assertEqual([r['item_id'] for r in market.rank(rows,market.DEFAULT)], ['2','3','1','4','8','5'])
        self.assertEqual(market.rank(rows,dict(market.DEFAULT,sort='collect_count'))[0]['item_id'], '5')
        self.assertIsNone(market.count('2万+'))
        self.assertEqual(market.count('0'),0)

    def test_keyword_retains_web_order_and_prices(self):
        opts = market.strategy({'keyword':'示例模板'})
        def card(index,title,price='2',wants=10):
            return dict(item_id=str(1000000+index),title=title,price=price,labels=[dict(group='r3',text=f'{wants}人想要')])
        native = [card(0,'游戏主机','900'), card(1,'实体卡代领 网盘发货',wants=1000),
                  *[card(i,'商品标题') for i in range(2,24)],card(24,'拍下，度盘秒发',wants=1)]
        batch = market.matching_cards(dict(result_kind='search',items=native),opts)
        self.assertEqual(batch,native)
        self.assertEqual(len(market.matching_cards(dict(result_kind='search',items=native),market.DEFAULT)),24)
        web = service.web_results(batch,'示例模板',opts)
        self.assertEqual([r['item_id'] for r in web['cards']],[c['item_id'] for c in native])
        self.assertFalse(web['cards'][0]['within_price'])
        self.assertEqual(market.file_evidence(native[-1]),'度盘秒发')
        self.assertIsNone(market.file_evidence(dict(title='不提供度盘秒发')))

    def test_offer_must_be_a_deliverable_file(self):
        for title in ('网盘会员激活码', '虚拟商品 自动发货', '在线视频课程 仅限在线观看',
                      '纸质书附送 PDF', '会员充值 网盘分享', '无网盘链接 自动发货'):
            self.assertIsNone(market.file_evidence(dict(title=title)), title)
        for title in ('可打印 PDF 图纸', '本套配方网盘发货', 'PS 调色源文件'):
            self.assertTrue(market.file_evidence(dict(title=title)), title)

    def test_failing_cloud_read_preserves_previous_board(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(service,'DATABASE',str(Path(temp)/'heat.db')):
            service.setup()
            with service.db() as conn:
                service.save_board(conn,1,{'source':'archive'},[{'item_id':'1234567','title':'PDF 图纸'}])
            with patch.object(service,'read_platform',side_effect=ValueError('平台限制')):
                with self.assertRaises(ValueError):
                    service.run_job(dict(uid=1,kind='search',args='{}'))
            with service.db() as conn:
                self.assertEqual(service.state(conn,1)['ranked'][0]['item_id'],'1234567')
                self.assertEqual(service.state(conn,2)['ranked'],[])

    def test_stop_persists_only_verified_items_across_and_within_batches(self):
        cards = [dict(item_id=str(1100000+i), price='1', labels=[]) for i in range(15)]
        calls = []
        def read(uid, mode, **job):
            calls.append(mode)
            if mode == 'search_batch':
                return 'account', dict(rows=[cards], stopped=None)
            ids = job['ids']
            stop = len(calls) == 3
            rows = [dict(item_id=i, price='1', title='PDF 电子书', status='在线', price_kind='fixed',
                         want_count=8) for i in (ids[:2] if stop else ids)]
            if stop:
                rows[-1]['title'] = '纸质书'
            return 'account', dict(rows=rows, stopped='PLATFORM_ACCESS_DENIED' if stop else None)
        with tempfile.TemporaryDirectory() as folder, patch.object(service,'DATABASE',str(Path(folder)/'state.db')):
            service.setup()
            with service.db() as conn:
                service.enqueue(conn,1,'search',dict(market.DEFAULT,topics=['电子书']))
                job = conn.execute('SELECT * FROM jobs').fetchone()
            with patch.object(service,'read_platform',side_effect=read):
                message, status = service.run_job(job)
            self.assertEqual(calls, ['search_batch','detail_batch','detail_batch'])
            self.assertEqual(status, 'partial')
            self.assertIn('已核验 7/15', message)
            with service.db() as conn:
                board = service.state(conn,1)
            self.assertEqual(board['manual_search']['state'], 'partial')
            self.assertIsNone(board['manual_search']['web_results'])
            self.assertTrue(board['snapshot']['partial'])
            self.assertEqual([p['item_id'] for p in board['ranked']], [c['item_id'] for c in cards[:6]])

    def test_stop_during_search_keeps_previous_snapshot_without_more_reads(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(service,'DATABASE',str(Path(folder)/'state.db')):
            service.setup()
            history = dict(source='archive',captured=101)
            with service.db() as conn:
                service.save_board(conn,1,history,[dict(item_id='1234567', title='PDF 文件')])
            reply = ('account', dict(rows=[[]], stopped='RATE_LIMITED'))
            with patch.object(service,'read_platform',return_value=reply) as read:
                message, status = service.run_job(dict(uid=1,kind='search',args='{}'))
            self.assertEqual(read.call_count, 1)
            self.assertEqual(status,'blocked')
            self.assertIn('已读 1/8',message)
            with service.db() as conn:
                board=service.state(conn,1)
            self.assertEqual(board['snapshot'],history)
            self.assertEqual(len(board['ranked']),1)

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
                service.enqueue(conn,1,'search',opts)
                board=service.state(conn,1)
                self.assertEqual(board['manual_search']['state'], 'queued')
                self.assertEqual(board['active_manual']['id'], board['manual_search']['id'])
                conn.execute("UPDATE jobs SET state='failed',message='平台限制' WHERE slot IS NULL")
                self.assertEqual(service.state(conn,1)['manual_search']['message'],'平台限制')
                self.assertIsNone(service.state(conn,1)['active_manual'])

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
