import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import market
import sample_board as sample
import service


def item(key,**values):
    return dict(dict(item_id=key,title='测试图纸 PDF',description='百度网盘发货',status='在售',
                     price_kind='fixed',price='1',want_count=5,collect_count=None,browse_count=None,
                     seller_id='101',seller='测试卖家',images=[],url='/',seller_url='/'),**values)


class SampleTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for mock in (patch.object(service,'DATABASE',str(Path(folder.name)/'selection.db')),patch.object(service.time,'sleep')):
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()

    def test_public_links_no_search_offsite_duplicates(self):
        prefix='https://www.goofish.com/'
        links=[dict(url=prefix+'item?id=100001',text=''),dict(url=prefix+'item?id=100001',text='图纸 PDF ¥ 0.50'),
               dict(url=prefix+'search?q=ignored',text='搜索'),dict(url='https://example.org/item?id=100002',text='跳转')]
        self.assertEqual(sample.cards_from_links(links),[dict(item_id='100001',title='图纸 PDF',price='0.50')])

    def test_collect_discards_ineligible_and_history_deduplicates(self):
        first=1700000000
        cards=[dict(item_id=str(100001+i),title='网盘 PDF',price='1') for i in range(3)]
        rows=[item('100001',want_count=20),item('100002',description='邮箱发送'),item('100003',price='99')]
        with patch.object(service.time,'time',return_value=first),patch.object(service,'read_batch',side_effect=[('acct',cards,None),('acct',rows,None)]):
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'done')
        with service.db() as conn:
            self.assertEqual(sample.history(conn,1,1)['items'],[])
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['items'][0]['item_id'],'100001')
            conn.execute('UPDATE collection_history SET current=0')
            self.assertEqual(conn.execute('SELECT count(*) FROM products').fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0],1)
            service.store_reading(conn,1,item('100001',want_count=20),first,'分享导入',market.DEFAULT,True)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0],1)
            service.store_reading(conn,1,item('100001',want_count=28),first+86400,'重点复查',market.DEFAULT)
            history=sample.history(conn,1,1)
            self.assertEqual((history['total'],history['items'][0]['want_count'],history['items'][0]['at']),(1,28,first+86400))
            with patch.object(service.time,'time',return_value=first+86400):
                rising=service.state(conn,1)['heat_history']['rising_windows']['1']
            self.assertEqual(rising[0]['change']['want_count']['delta'],8)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0],2)

    def test_migration_preserves_independent_records_and_schedules(self):
        with service.db() as conn:
            service.upsert(conn,1,item('100001',detail_checked_at=1700000000),False)
            service.upsert(conn,1,item('100002',description='邮箱发送'),False)
            service.upsert(conn,1,item('100003',price='99'),True)
            conn.execute('INSERT INTO heat_boards VALUES(?,?,?)',
                         (1,'{}',json.dumps([item('100004',detail_checked_at=1700000002)])))
            conn.execute("CREATE TABLE sample_runs(uid,item)")
            conn.execute("CREATE TABLE heat_candidates(uid,item)")
            conn.execute("CREATE TABLE recommendation_cards(uid,item,home,seen)")
            conn.execute("INSERT INTO recommendation_cards VALUES(1,'100001',1,1700000001)")
            conn.execute("INSERT INTO schedules VALUES(1,'legacy','{}',1)")
            conn.execute('PRAGMA user_version=5')
        service.setup()
        service.setup()
        with service.db() as conn:
            self.assertEqual([r['item_id'] for r in sample.history(conn,1,1)['items']],['100001','100004'])
            self.assertEqual([r[0] for r in conn.execute('SELECT item FROM products ORDER BY item')],['100001','100003','100004'])
            self.assertEqual(conn.execute('SELECT count(*) FROM schedules').fetchone()[0],1)
            self.assertEqual(conn.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('sample_runs','heat_candidates','recommendation_cards')").fetchone()[0],0)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0],0)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['captured'],1700000001)

    def test_history_paginates_unique_latest_products(self):
        with service.db() as conn:
            for i in range(12):
                service.store_reading(conn,1,item(str(100000+i)),1700000000+i,'首页采集',market.DEFAULT)
            first=sample.history(conn,1,1)
            second=sample.history(conn,1,2)
            self.assertEqual((first['total'],first['pages'],len(first['items']),len(second['items'])),(12,2,10,2))
            self.assertEqual(sample.history(conn,2,1)['total'],0)

    def test_history_sorts_first_entry_before_pagination_and_keeps_unknown_last(self):
        with service.db() as conn:
            for index in range(12):
                key=str(800001+index)
                with patch.object(service.time,'time',return_value=1700000000+index):
                    service.store_reading(conn,1,item(key),1700001000-index,'首页采集',market.DEFAULT)
            # 老商品的最新复查不能改变其排序，未知时间排末尾，同秒按 ID 稳定分页。
            service.store_reading(conn,1,item('800001',want_count=99),1700099999,'复查',market.DEFAULT)
            conn.execute("UPDATE products SET collected_at=NULL WHERE item='800012'")
            conn.execute("UPDATE products SET collected_at=1700000010 WHERE item='800010'")
            first=sample.history(conn,1,1)
            second=sample.history(conn,1,2)
            keys=[row['item_id'] for row in first['items']+second['items']]
            self.assertEqual(keys,['800010','800011',*[str(key) for key in range(800009,800000,-1)],'800012'])
            self.assertEqual((first['total'],first['pages'],second['page']),(12,2,2))
            self.assertEqual(first['items'][0]['collected_at'],1700000010)
            self.assertIsNone(second['items'][-1]['collected_at'])
            self.assertEqual(sample.history(conn,2,1)['total'],0)

    def test_history_adds_saved_presentation_without_replacing_archive_or_crossing_users(self):
        with service.db() as conn:
            service.store_reading(conn,1,item('100001',want_count=11),1700000000,'首页采集',market.DEFAULT)
            service.upsert(conn,1,item('100001',title='未归档新标题',want_count=999,images=['/fixture.png'],
                                     seller='本用户卖家',seller_url='/seller',url='/item',category='图纸'),False)
            service.store_reading(conn,1,item('100002',want_count=7),1700000001,'首页采集',market.DEFAULT)
            conn.execute("DELETE FROM products WHERE uid=1 AND item='100002'")
            service.upsert(conn,2,item('100002',seller='其他用户卖家',images=['/other.png']),False)
            with patch.object(service,'read_platform') as read:
                result=sample.history(conn,1,1)
                read.assert_not_called()
            self.assertEqual(result['total'],2)
            archived={r['item_id']:r for r in result['items']}
            self.assertEqual((archived['100001']['want_count'],archived['100001']['at'],archived['100001']['title']),
                             (11,1700000000,'测试图纸 PDF'))
            self.assertEqual((archived['100001']['seller'],archived['100001']['images'],archived['100001']['category']),
                             ('本用户卖家',['/fixture.png'],'图纸'))
            self.assertEqual((archived['100002']['want_count'],archived['100002']['at']),(7,1700000001))
            self.assertNotIn('seller',archived['100002'])
            self.assertNotIn('images',archived['100002'])

    def test_legacy_orphans_require_real_detail_observations_to_join_history(self):
        now=1800000000
        with service.db() as conn:
            service.upsert(conn,1,item('100001',detail_reused=True,want_count=999),False)
            service.upsert(conn,1,item('100002',want_count=1000),False)
            service.upsert(conn,1,item('100003',price='99'),False)
            service.upsert(conn,2,item('100001'),False)
            for key in ('100001','100003'):
                service.heat_history.observe(conn,1,item(key,want_count=10),now-86400,'detail')
                service.heat_history.observe(conn,1,item(key,want_count=12),now,'detail')
            service.heat_history.watch(conn,1,'100002',True)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['eligible'],0)
            self.assertFalse(service.heat_history.state(conn,1,now)['rising_windows']['1'])
            conn.execute('PRAGMA user_version=9')
        with patch.object(service,'read_platform') as read:
            service.setup()
            service.setup()
            read.assert_not_called()
        with service.db() as conn:
            history=sample.history(conn,1,1)
            self.assertEqual(history['total'],1)
            self.assertEqual((history['items'][0]['item_id'],history['items'][0]['want_count'],history['items'][0]['at']),('100001',12,now))
            self.assertEqual(conn.execute('SELECT first_seen FROM collection_history').fetchone()[0],now-86400)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['items'],[])
            self.assertEqual(sample.board(conn,2,market.DEFAULT)['eligible'],0)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0],4)
            self.assertEqual(service.heat_history.watched(conn,1),['100002'])
            self.assertEqual(service.heat_history.state(conn,1,now)['rising_windows']['1'][0]['change']['want_count']['delta'],2)

    def test_history_limit_preserves_watch_new_and_independent_records(self):
        now=1800000000
        with patch.object(sample,'HISTORY_LIMIT',3):
            with service.db() as conn:
                with patch.object(service.time,'time',return_value=now-10*86400):
                    for i in range(3):
                        service.store_reading(conn,1,item(str(100000+i)),now-10*86400+i,'首页采集',market.DEFAULT)
                sample_key='100000'
                import heat_history
                heat_history.watch(conn,1,sample_key,True)
                conn.execute("UPDATE products SET imported=1 WHERE item='100001'")
                with patch.object(service.time,'time',return_value=now):
                    service.store_reading(conn,1,item('100003'),now,'首页采集',market.DEFAULT)
                keys={r['item_id'] for r in sample.history(conn,1,1)['items']}
                self.assertEqual(keys,{'100000','100002','100003'})
                self.assertTrue(conn.execute("SELECT 1 FROM products WHERE item='100001' AND imported=1").fetchone())
                self.assertEqual(conn.execute('SELECT count(*) FROM collection_history').fetchone()[0],3)

    def test_stops_without_further_platform_requests(self):
        with patch.object(service,'read_platform',side_effect=market.PlatformStop('VERIFY_REQUIRED')) as read:
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'blocked')
            self.assertEqual(read.call_count,1)
        with service.db() as conn:
            self.assertTrue(service.state(conn,1)['sample_hold'])
            self.assertTrue(service.pause_info(conn,1))

    def test_prioritizes_unseen_in_range_without_saving_cards(self):
        cards=[dict(item_id=str(100000+i),title='网盘 PDF',price='2') for i in range(8)]
        with service.db() as conn:
            service.store_reading(conn,1,item('100000'),100,'首页采集',market.DEFAULT)
            picked,_,stats=sample.detail_plan(conn,1,cards,market.DEFAULT,120)
            self.assertEqual((len(picked),stats['archived']),(7,1))
            self.assertNotIn('100000',picked)
            self.assertFalse(conn.execute("SELECT 1 FROM sqlite_master WHERE name='recommendation_cards'").fetchone())

    def test_pages_include_all_eligible_items_and_keep_stable_rank_and_user_scope(self):
        with service.db() as conn:
            for i in range(48):
                service.store_reading(conn,1,item(str(100000+i),want_count=i//2),1700000000,'首页采集',market.DEFAULT)
            service.store_reading(conn,1,item('200000',want_count=None),1700000000,'首页采集',market.DEFAULT)
            service.store_reading(conn,1,item('200001',price='999'),1700000000,'首页采集',market.DEFAULT)
            service.store_reading(conn,2,item('300000',want_count=1000),1700000000,'首页采集',market.DEFAULT)
            conn.execute('UPDATE collection_history SET current=1')
            rows=[]
            with patch.object(service,'read_platform') as read:
                for page in range(1,6):
                    board=service.action(conn,1,dict(action='sample_page',page=page))['sample_board']
                    self.assertEqual((board['page'],board['pages'],board['page_size']), (page,5,10))
                    self.assertEqual((board['eligible'],board['missing']), (49,1))
                    self.assertEqual(len(board['items']),10 if page<5 else 8)
                    rows.extend(board['items'])
                read.assert_not_called()
            expected=sorted(rows,key=lambda row:(-row['want_count'],row['item_id']))
            self.assertEqual(rows,expected)
            self.assertEqual(len({row['item_id'] for row in rows}),48)
            self.assertEqual(sample.board(conn,1,market.DEFAULT,99)['page'],5)
            self.assertEqual(sample.board(conn,3,market.DEFAULT,9)['items'],[])
            self.assertEqual(sample.board(conn,3,market.DEFAULT,9)['page'],1)
            for page in (0,-1,'2',True,None,1.5):
                with self.assertRaises(ValueError):
                    service.action(conn,1,dict(action='sample_page',page=page))

    def test_rounds_archive_previous_exclude_history_and_preserve_metrics(self):
        first=1700000000
        def collect(at,cards,details=None,stop=None):
            batches=[('acct',[item(key) for key in cards],None)]
            if details is not None:
                batches.append(('acct',details,stop))
            with patch.object(service.time,'time',return_value=at),patch.object(service,'read_batch',side_effect=batches) as read:
                result=service.collect_sample(1,market.DEFAULT)
            return result,read.call_count
        self.assertEqual(collect(first,['100001'],[item('100001')])[0][1],'done')
        self.assertEqual(collect(first+100,['100001','100002'],[item('100002',want_count=8)])[0][1],'done')
        with service.db() as conn:
            self.assertEqual(sample.history(conn,1,1)['total'],1)
            self.assertEqual(service.state(conn,1)['history_total'],1)
            board=sample.board(conn,1,market.DEFAULT)
            self.assertEqual((board['eligible'],board['items'][0]['item_id'],board['items'][0]['collected_at']),(1,'100002',first+100))
            self.assertEqual(sample.detail_plan(conn,1,[item('100001'),item('100002')],market.DEFAULT,first+100)[0],[])
            service.store_reading(conn,1,item('100001',want_count=15),first+86400,'历史复查',market.DEFAULT)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['eligible'],1)
            rising=service.heat_history.state(conn,1,first+86400)['rising_windows']['1']
            self.assertEqual(rising[0]['change']['want_count']['delta'],10)
        self.assertEqual(collect(first+86500,['100001','100002'])[1],1)
        with service.db() as conn:
            self.assertEqual(sample.history(conn,1,1)['total'],2)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['eligible'],0)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0],3)

    def test_failed_round_preserves_board_partial_round_switches_atomically(self):
        now=1700000000
        with service.db() as conn:
            service.store_reading(conn,1,item('100001'),now,'首页采集',market.DEFAULT,current=True)
            service.store_reading(conn,2,item('200001'),now,'首页采集',market.DEFAULT,current=True)
            conn.execute('INSERT INTO sample_status VALUES(1,?)',(now,))
        for response in ([('acct',[], '平台限制')], [('acct',[item('100002')],None),('acct',[],'平台限制')],
                         [('acct',[item('100002')],None),('acct',[],None)]):
            with patch.object(service,'read_batch',side_effect=response):
                service.collect_sample(1,market.DEFAULT)
            with service.db() as conn:
                self.assertEqual(sample.board(conn,1,market.DEFAULT)['items'][0]['item_id'],'100001')
                self.assertEqual(sample.board(conn,1,market.DEFAULT)['captured'],now)
        with patch.object(service,'read_batch',side_effect=[('acct',[item('100002'),item('100003')],None),('acct',[item('100002')],'平台限制')]):
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'partial')
        with service.db() as conn:
            self.assertEqual([r['item_id'] for r in sample.history(conn,1,1)['items']],['100001'])
            self.assertEqual([r['item_id'] for r in sample.board(conn,1,market.DEFAULT)['items']],['100002'])
            self.assertEqual([r['item_id'] for r in sample.board(conn,2,market.DEFAULT)['items']],['200001'])
        with patch.object(service,'read_batch',side_effect=[('acct',[item('100004')],None),('acct',[item('100004'),item('999999')],None)]):
            with self.assertRaisesRegex(ValueError,'ID 不匹配'):
                service.collect_sample(1,market.DEFAULT)
        service.setup()
        with service.db() as conn:
            self.assertEqual([r['item_id'] for r in sample.board(conn,1,market.DEFAULT)['items']],['100002'])
            self.assertFalse(conn.execute("SELECT 1 FROM products WHERE item='100004'").fetchone())

    def test_schema_ten_migrates_existing_rows_to_history_once(self):
        with service.db() as conn,patch.object(service.time,'time',return_value=1700000000):
            service.store_reading(conn,1,item('100001'),1700000000,'首页采集',market.DEFAULT)
            conn.execute('ALTER TABLE collection_history DROP COLUMN current')
            conn.execute('PRAGMA user_version=10')
        service.setup()
        service.setup()
        with service.db() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],15)
            self.assertEqual(sample.history(conn,1,1)['total'],1)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['eligible'],0)
            self.assertEqual(conn.execute('SELECT at,first_seen,current FROM collection_history').fetchone()[:],(1700000000,1700000000,0))

    def test_first_persistence_time_is_fixed_across_views_reimports_and_restart(self):
        first=1700000000
        with service.db() as conn,patch.object(service.time,'time',return_value=first):
            # 旧的来源观测时间不能替代此用户首次实际入库时间。
            service.store_reading(conn,1,item('100001'),first-3600,'首页采集',market.DEFAULT,current=True)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['items'][0]['collected_at'],first)
        with service.db() as conn,patch.object(service.time,'time',return_value=first+86400):
            conn.execute('UPDATE collection_history SET current=0')
            service.store_reading(conn,1,item('100001',want_count=15,collected_at=first+999),first+86400,'分享导入',market.DEFAULT,True)
            service.store_reading(conn,2,item('100001'),first+86400,'分享导入',market.DEFAULT,True)
            archived=sample.history(conn,1,1)['items'][0]
            self.assertEqual((archived['collected_at'],archived['at']),(first,first+86400))
            saved=service.state(conn,1)
            self.assertEqual(saved['imports'][0]['collected_at'],first)
            for window in ('1','3','7'):
                row=saved['heat_history']['windows'][window][0]
                self.assertEqual((row['collected_at'],row['at']),(first,first+86400))
            self.assertEqual(service.state(conn,2)['imports'][0]['collected_at'],first+86400)
        service.setup()
        with service.db() as conn,patch.object(service.time,'time',return_value=first+2*86400):
            service.store_reading(conn,1,item('100001',want_count=25),first+2*86400,'定时复查',market.DEFAULT)
            self.assertEqual(service.state(conn,1)['imports'][0]['collected_at'],first)
            self.assertEqual(sample.history(conn,1,1)['items'][0]['collected_at'],first)
            self.assertEqual(conn.execute('SELECT first_seen FROM collection_history WHERE uid=1').fetchone()[0],first)

    def test_legacy_first_time_uses_earliest_local_evidence_once_and_keeps_unknown_empty(self):
        first=1700000000
        with service.db() as conn:
            # 重建上个版本的四列 products，验证真实升级路径与跨用户隔离。
            conn.execute('ALTER TABLE products DROP COLUMN collected_at')
            for uid,key,detail in ((1,'100001',item('100001',detail_checked_at=first+400)),
                                   (1,'100002',item('100002')),(2,'100001',item('100001',detail_checked_at=first+600))):
                conn.execute('INSERT INTO products VALUES(?,?,?,1)',(uid,key,json.dumps(detail)))
            conn.execute('INSERT INTO collection_history VALUES(?,?,?,?,?,0)',(1,'100001',first+300,'{}',first+100))
            service.heat_history.observe(conn,1,item('100001'),first,'detail')
            conn.execute('PRAGMA user_version=11')
        service.setup()
        with service.db() as conn:
            self.assertEqual([tuple(row) for row in conn.execute('SELECT uid,item,collected_at FROM products ORDER BY uid,item')],
                             [(1,'100001',first),(1,'100002',None),(2,'100001',first+600)])
            # 不能用新复查或升级时刻填充无法追溯的原始入库时间。
            service.store_reading(conn,1,item('100002'),first+86400,'复查',market.DEFAULT,True)
        service.setup()
        with service.db() as conn:
            self.assertEqual(conn.execute("SELECT collected_at FROM products WHERE uid=1 AND item='100001'").fetchone()[0],first)
            self.assertIsNone(conn.execute("SELECT collected_at FROM products WHERE uid=1 AND item='100002'").fetchone()[0])
            self.assertIsNone(next(row for row in sample.history(conn,1,1)['items'] if row['item_id']=='100002')['collected_at'])
            self.assertIsNone(next(row for row in service.heat_history.state(conn,1,first+86400)['windows']['1'] if row['item']=='100002')['collected_at'])

    def test_history_limit_excludes_current_and_never_evicts_current_board(self):
        with patch.object(sample,'HISTORY_LIMIT',2),service.db() as conn:
            service.store_reading(conn,1,item('100001'),100,'首页采集',market.DEFAULT,current=True)
            with patch.object(service.time,'time',return_value=200):
                for key in ('100002','100003','100004'):
                    service.store_reading(conn,1,item(key),200,'分享导入',market.DEFAULT)
            # 全部处于七天观察期，先允许暂时超额，保护到期后验证容量与本轮隔离。
            self.assertEqual(sample.history(conn,1,1)['total'],3)
            sample.prune_history(conn,1,200+8*86400,service.protected_history)
            self.assertEqual(sample.history(conn,1,1)['total'],2)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['items'][0]['item_id'],'100001')


    def test_collection_reads_all_31_candidates_in_serial_small_batches(self):
        now=1700000000
        cards=[dict(item_id=str(100000+i),title='网盘 PDF',price='1') for i in range(31)]
        rows=[item(card['item_id']) for card in cards]
        rows[1]['want_count']=None
        rows[2]['description']='邮箱发货'
        rows[3]['price']='99'
        responses=[('acct',cards,None)]+[('acct',rows[start:start+3],None) for start in range(0,31,3)]
        with patch.object(service.time,'time',return_value=now),patch.object(service,'read_batch',side_effect=responses) as read:
            message,status=service.collect_sample(1,market.DEFAULT)
        self.assertEqual(status,'done')
        self.assertEqual(read.call_count,12)
        self.assertEqual(service.time.sleep.call_count,11)
        self.assertTrue(all(call.args==(3,) for call in service.time.sleep.call_args_list))
        requested=[call.kwargs['ids'] for call in read.call_args_list[1:]]
        self.assertTrue(all(len(batch)<=3 for batch in requested))
        self.assertEqual([key for batch in requested for key in batch],[card['item_id'] for card in cards])
        expected=dict(homepage=31,candidates=31,details=31,ranked=28)
        self.assertIn('实读详情 31 件',message)
        with service.db() as conn:
            board=sample.board(conn,1,market.DEFAULT)
            self.assertEqual(board['collection_counts'],expected)
            self.assertEqual((board['eligible'],board['missing']),(29,1))
            self.assertEqual(service.state(conn,1)['sample_board']['collection_counts'],expected)
            self.assertIsNone(sample.board(conn,2,market.DEFAULT)['collection_counts'])
            self.assertEqual(conn.execute('SELECT count(*) FROM products').fetchone()[0],29)
            service.store_reading(conn,1,item('100000',want_count=30),now+100,'手动复查',market.DEFAULT)
            self.assertEqual(sample.board(conn,1,market.DEFAULT,page=2)['collection_counts'],expected)
        service.setup()
        with service.db() as conn:
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['collection_counts'],expected)

    def test_two_price_spot_checks_only_after_in_range_and_never_repeat_history(self):
        cards=[dict(item_id=str(100000+i),title='普通标题',price='99' if 10<=i<17 else '1') for i in range(32)]
        with service.db() as conn:
            for card in cards[:10]:
                service.store_reading(conn,1,item(card['item_id']),1700000000,'首页采集',market.DEFAULT)
        requested=[]
        def read(uid,mode,**job):
            if mode=='recommendations':
                return 'acct',cards+[cards[10]],None
            requested.extend(job['ids'])
            rows=[item(key,price='1' if key in ('100010','100031') or key<'100010' else '29',want_count=100)
                  for key in job['ids']]
            return 'acct',rows,None
        with patch.object(service,'read_batch',side_effect=read):
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'done')
        self.assertCountEqual(requested[:-2],[card['item_id'] for card in cards[17:]])
        self.assertEqual(requested[-2:],['100010','100011'])
        with service.db() as conn:
            board=sample.board(conn,1,market.DEFAULT)
            self.assertEqual(board['collection_counts'],dict(homepage=32,candidates=17,details=17,ranked=2))
            self.assertEqual({row['item_id'] for row in board['items']},{'100010','100031'})
            history=sample.history(conn,1,1)
            self.assertEqual(history['total'],10)
            self.assertTrue(all(row['want_count']==5 for row in history['items']))

    def test_collection_counts_partial_timeout_failure_and_empty_replacement(self):
        cards=[item(str(100000+i)) for i in range(8)]
        for failure in (('acct',[],'要求验证'),market.BatchTimeout('超时')):
            with self.subTest(failure=str(failure)):
                responses=[('acct',cards,None),('acct',cards[:3],None),failure]
                with patch.object(service.time,'time',return_value=1700000000),patch.object(service,'read_batch',side_effect=responses) as read:
                    self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'partial')
                    self.assertEqual(read.call_count,3)
                with service.db() as conn:
                    self.assertEqual(sample.board(conn,1,market.DEFAULT)['collection_counts'],dict(homepage=8,candidates=8,details=3,ranked=3))
                    # 下一种失败场景重新使用同一批 ID，同时重置跨轮来源记录。
                    conn.execute('DELETE FROM collection_history')
                    conn.execute('DELETE FROM selection_origins')
        with patch.object(service,'read_batch',side_effect=[('acct',[item('900001')],None),('acct',[],None)]):
            service.collect_sample(1,market.DEFAULT)
        with service.db() as conn:
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['collection_counts'],dict(homepage=8,candidates=8,details=3,ranked=3))
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['captured'],1700000000)
        with patch.object(service,'read_batch',return_value=('acct',[],None)):
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'done')
        with service.db() as conn:
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['collection_counts'],dict(homepage=0,candidates=0,details=0,ranked=0))
            conn.execute('UPDATE sample_collection_counts SET seen=0')
            self.assertIsNone(sample.board(conn,1,market.DEFAULT)['collection_counts'])

    def test_partial_collection_screens_returned_details_and_retains_qualified_items(self):
        for uid,later_batch in ((1,False),(2,True)):
            with self.subTest(later_batch=later_batch):
                cards=[item(str(800000+i)) for i in range(12)]
                rows=[cards[0],dict(cards[1],description='邮箱发送'),dict(cards[2],want_count=None)]
                responses=[('acct',cards,None),('acct',rows,None if later_batch else '要求验证')]
                if later_batch:
                    responses.append(('acct',[],'要求验证'))
                with patch.object(service.time,'time',return_value=1700000000),patch.object(service,'read_batch',side_effect=responses) as read:
                    message,status=service.collect_sample(uid,market.DEFAULT)
                    self.assertEqual(status,'partial')
                    self.assertEqual(read.call_count,3 if later_batch else 2)
                self.assertIn('已读详情已完成筛选',message)
                self.assertIn('新增入榜 1 件',message)
                self.assertIn('详情未获取 9 件',message)
                self.assertNotIn('未入榜',message)
                self.assertIn('要求验证',message)
                with service.db() as conn:
                    board=sample.board(conn,uid,market.DEFAULT)
                    self.assertEqual([row['item_id'] for row in board['items']],['800000'])
                    self.assertEqual((board['eligible'],board['missing']),(2,1))
                    self.assertEqual(board['collection_counts'],dict(homepage=12,candidates=12,details=3,ranked=1))
                    self.assertEqual(conn.execute('SELECT count(*) FROM products WHERE uid=?',(uid,)).fetchone()[0],2)
                    self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples WHERE uid=?',(uid,)).fetchone()[0],1)
                    self.assertFalse(conn.execute('SELECT 1 FROM products WHERE uid=? AND item=?',(uid,'800001')).fetchone())
        service.setup()
        with service.db() as conn:
            for uid in (1,2):
                self.assertEqual([row['item_id'] for row in sample.board(conn,uid,market.DEFAULT)['items']],['800000'])

    def test_legacy_collection_counts_stay_unknown(self):
        with service.db() as conn:
            conn.execute('INSERT INTO sample_status VALUES(1,1700000000)')
            self.assertIsNone(sample.board(conn,1,market.DEFAULT)['collection_counts'])

    def test_recent_only_remembers_rejections_and_rechecks_changed_cards_or_price_rules(self):
        now=1700000000
        cards=[item('999001'),item('999002'),item('999003')]
        with patch.object(service.time,'time',return_value=now),patch.object(service,'read_batch',side_effect=[
            ('acct',cards,None),('acct',[dict(cards[0],price='29'),cards[1]],'中断')]):
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'partial')
        with service.db() as conn:
            def plan(at=now,uid=1,opts=market.DEFAULT):
                return sample.detail_plan(conn,uid,cards,opts,at)[0]
            self.assertEqual(plan(),['999003'])
            counts=sample.diagnostics(conn,1,now,now)
            self.assertEqual(counts['last']['price'],1)
            self.assertEqual(counts['accounts'][0]['details'],2)
            self.assertEqual(counts['accounts'][0]['ranked'],1)
            self.assertEqual(len(plan(uid=2)),3)
            self.assertIn('999001',plan(opts=dict(market.DEFAULT,maximum='30')))
            self.assertIn('999001',plan(now+sample.RECHECK_AFTER))
            cards[0]['price']='2'
            self.assertIn('999001',plan())
