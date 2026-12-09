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
            self.assertEqual([r['item_id'] for r in sample.history(conn,1,1)['items']],['100001'])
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
            self.assertEqual([r['item_id'] for r in sample.history(conn,1,1)['items']],['100004','100001'])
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
            picked=sample.next_details(conn,1,cards,market.DEFAULT)
            self.assertEqual(len(picked),3)
            self.assertNotIn('100000',picked)
            self.assertFalse(conn.execute("SELECT 1 FROM sqlite_master WHERE name='recommendation_cards'").fetchone())

    def test_pages_include_all_eligible_items_and_keep_stable_rank_and_user_scope(self):
        with service.db() as conn:
            for i in range(48):
                service.upsert(conn,1,item(str(100000+i),want_count=i//2),False)
            service.upsert(conn,1,item('200000',want_count=None),False)
            service.upsert(conn,1,item('200001',price='999'),False)
            service.upsert(conn,2,item('300000',want_count=1000),False)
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
