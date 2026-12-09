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

    def test_history_snapshots_and_review_share_item_without_fabricating_a_second_read(self):
        import heat_history as hist
        from datetime import datetime
        first=1700000000
        product=item('100001',want_count=20)
        card={k:product[k] for k in ('item_id','title','price')}
        for i in range(2):
            with service.db() as conn:
                service.enqueue(conn,1,'sample',market.DEFAULT,'test '+str(i))
                job=conn.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 1').fetchone()
            responses=[('fixture',dict(rows=[card],stopped=None))]
            if not i:
                responses.append(('fixture',dict(rows=[product],stopped=None)))
            with patch.object(service.time,'time',return_value=first+i*hist.DAY),patch.object(service,'read_platform',side_effect=responses):
                service.run_job(job)
        with service.db() as conn:
            runs=sample.history(conn,1,1)['runs']
            self.assertEqual([r['cards'][0]['new'] for r in runs],[False,True])
            self.assertEqual(runs[0]['details'],[])
            self.assertEqual(runs[1]['details'][0]['want_count'],20)
            self.assertEqual(sample.history(conn,2,1)['total'],0)
            hist.watch(conn,1,'100001',True)
        with patch.object(service.time,'time',return_value=first+hist.DAY),patch.object(service,'read_batch',return_value=('fixture',[dict(product,want_count=28)],None)):
            self.assertEqual(service.review_heat(1,False)[1],'done')
        with service.db() as conn:
            outside=item('100002',price='99')
            service.upsert(conn,1,outside,True)
            hist.observe(conn,1,outside,first,'detail')
            hist.observe(conn,1,dict(outside,want_count=200),first+hist.DAY,'detail')
            with patch.object(service.time,'time',return_value=first+hist.DAY):
                board=service.state(conn,1)
            self.assertEqual(board['history_total'],2)
            self.assertEqual(board['sample_board']['items'][0]['want_count'],28)
            rising=board['heat_history']['rising_windows']['1']
            self.assertEqual([(r['item'],r['change']['want_count']['delta']) for r in rising],[('100001',8)])
            self.assertEqual(sample.history(conn,1,1)['runs'][1]['details'][0]['want_count'],20)
            service.action(conn,1,dict(action='create_schedule',id='60000000-0000-4000-8000-000000000058',scope='sample',
                                       options=dict(market.DEFAULT,at='10:30',weekdays=list(range(7)))))
            with tempfile.NamedTemporaryFile() as catalog,patch.object(service.sitewide,'CATALOG',Path(catalog.name)):
                service.schedule(conn,datetime(2026,12,10,10,30,tzinfo=service.SHANGHAI))
                service.schedule(conn,datetime(2026,12,10,10,30,tzinfo=service.SHANGHAI))
            self.assertEqual(conn.execute("SELECT count(*) FROM jobs WHERE slot LIKE '%10:30' AND kind='sample'").fetchone()[0],1)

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
