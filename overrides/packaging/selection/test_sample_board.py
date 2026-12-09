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

    def test_seen_checked_and_missing_are_distinct_across_jobs_and_users(self):
        with service.db() as conn:
            service.upsert(conn,1,item('100003',want_count=None,browse_count=8),True)
            service.upsert(conn,1,item('100004',description='只发邮件'),True)
        cards=[dict(item_id='100001',title='测试图纸',price='1'),dict(item_id='100002',title='手机',price='999')]
        with patch.object(service,'read_platform',side_effect=[
              ('acct',dict(rows=cards,stopped=None)),('acct',dict(rows=[item('100001')],stopped=None)),
              ('acct',dict(rows=cards,stopped=None))]) as read:
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'done')
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'done')
            self.assertEqual([c.kwargs['mode'] for c in read.call_args_list],['recommendations','detail_batch','recommendations'])
        with service.db() as conn:
            b=sample.board(conn,1,market.DEFAULT)
            self.assertEqual((b['total'],b['checked'],b['eligible'],b['missing']), (4,3,2,1))
            self.assertEqual([r['item_id'] for r in b['items']],['100001'])
            self.assertEqual(sample.board(conn,2,market.DEFAULT)['total'],0)
            service.action(conn,1,{'action':'sample','options':dict(sort='browse_count')})
            self.assertEqual(service.state(conn,1)['sample_board']['items'][0]['item_id'],'100003')
            self.assertEqual(service.state(conn,1)['options']['sort'],'want_count')

    def test_stops_without_further_platform_requests(self):
        with patch.object(service,'read_platform',side_effect=market.PlatformStop('VERIFY_REQUIRED')) as read:
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'blocked')
            self.assertEqual(read.call_count,1)
        with service.db() as conn:
            self.assertTrue(service.state(conn,1)['sample_hold'])
            self.assertTrue(service.pause_info(conn,1))

    def test_queue_crosses_rounds_without_rechecking_attempted_or_expensive(self):
        with service.db() as conn:
            cards=[dict(item_id=str(100000+i),title='图纸 PDF',price='2') for i in range(8)]
            sample.remember(conn,1,cards,200000)
            first=sample.next_details(conn,1,market.DEFAULT,200000)
            self.assertEqual(len(first),3)
            conn.executemany('UPDATE recommendation_cards SET attempted=200000 WHERE uid=1 AND item=?',[(k,) for k in first])
            self.assertFalse(set(first)&set(sample.next_details(conn,1,market.DEFAULT,200001)))

    def test_historical_cards_keep_actual_timestamp_and_do_not_count_as_a_home_read(self):
        with service.db() as conn:
            card=dict(item_id='100042',title='PDF 图纸网盘发货',price='2',labels=[{'group':'r3','text':'18人想要'}])
            service.heat_history.observe(conn,1,card,200000,'card')
            sample.seed_history(conn)
            self.assertEqual(sample.next_details(conn,1,market.DEFAULT,200001),['100042'])
            self.assertIsNone(sample.board(conn,1,market.DEFAULT)['captured'])
            sample.remember(conn,1,[card],200002)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['captured'],200002)
            self.assertEqual(sample.board(conn,1,market.DEFAULT)['total'],1)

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
