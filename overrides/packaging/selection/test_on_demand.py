import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import market
import service


class OnDemandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        setting = patch.object(service,'DATABASE',str(Path(directory.name)/'db'))
        setting.start()
        self.addCleanup(setting.stop)
        service.setup()
        self.card = dict(item_id='1000001',title='模板 PDF',price='¥2',labels=[],seller_nick='卖家')
        self.detail = dict(item_id='1000001',title='模板 PDF',description='度盘秒发',price='2',status='在售',
                           price_kind='fixed',want_count=5,collect_count=2,browse_count=25,images=[])

    def execute(self,action):
        with service.db() as c:
            service.action(c,1,action)
            job=c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 1').fetchone()
        message,status=service.run_job(job)
        with service.db() as c:
            c.execute('UPDATE jobs SET state=?,message=? WHERE id=?',(status,message,job['id']))
        return job['id']

    def first_page(self):
        with patch.object(service,'read_platform',return_value=('acct',{'rows':[[self.card]],'stopped':None})) as read:
            source=self.execute(dict(action='search',options={'keyword':'模板'}))
        self.assertEqual([call.kwargs['mode'] for call in read.call_args_list],['search_batch'])
        return source

    def test_manual_and_scheduled_keywords_preserve_native_order_and_board(self):
        later=dict(self.card,item_id='1000002',title='实物',price='¥99',labels=[dict(group='r3',text='500人想要')])
        with service.db() as c:
            service.save_board(c,1,{'source':'cloud','account':'acct','partial':False},[self.detail])
        opts=market.strategy(dict(keyword='模板',sort='browse_count'))
        with patch.object(service,'read_platform',return_value=('acct',{'rows':[[self.card,later]],'stopped':None})) as read:
            self.execute(dict(action='search',options=opts))
            with service.db() as c:
                service.enqueue(c,1,'search',opts,slot='定时')
                job=c.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 1').fetchone()
            message,status=service.run_job(job)
            self.assertEqual([call.kwargs['mode'] for call in read.call_args_list],['search_batch','search_batch'])
            self.assertEqual(status,'done')
        with service.db() as c:
            board=service.state(c,1)
            self.assertEqual(board['manual_search']['id'],job['id'])
            self.assertTrue(board['manual_search']['scheduled'])
            rows=board['manual_search']['web_results']['cards']
            self.assertEqual([r['item_id'] for r in rows],['1000001','1000002'])
            self.assertFalse(rows[1]['within_price'])
            self.assertEqual(board['ranked'][0]['item_id'],'1000001')
            self.assertIsNone(board['latest_check'])
            self.assertEqual(c.execute('select count(*) from detail_cache').fetchone()[0],0)
            self.assertEqual(c.execute('select count(*) from heat_samples').fetchone()[0],0)
            with self.assertRaises(ValueError):service.action(c,1,dict(action='verify',search_id=job['id']))

    def test_block_preserves_saved_page_and_pauses_further_searches(self):
        source=self.first_page()
        with patch.object(service,'read_platform',return_value=('acct',{'rows':[],'stopped':'VERIFY_REQUIRED'})) as read:
            for _ in range(2):self.execute(dict(action='search',options={'keyword':'模板'}))
            self.assertEqual(read.call_count,1)
        with service.db() as c:
            board=service.state(c,1)
            self.assertEqual(board['pause']['reason'],'闲鱼要求安全验证')
            self.assertGreater(board['pause']['until'],time.time())
            self.assertIn('搜索首屏',board['manual_search']['message'])
            self.assertEqual(board['prior_page']['id'],source)

    def test_automatic_discovery_prior_board_and_cache_survive_partial_reads(self):
        other=dict(self.card,item_id='1000002')
        with service.db() as c:
            service.save_board(c,1,{'partial':False},[dict(self.detail,item_id='1000003')])
        def read(uid,mode,**kwargs):
            if mode=='search_batch':return 'acct',{'rows':[[self.card,other]],'stopped':None}
            return 'acct',{'rows':[dict(self.detail)],'stopped':'RATE_LIMITED'}
        with patch.object(service,'read_platform',side_effect=read):
            self.execute(dict(action='search',options={'topics':['电子书']}))
        with service.db() as c:
            board=service.state(c,1)
            self.assertEqual(board['latest_check']['state'],'partial')
            report=board['latest_check']['check_result']
            self.assertGreaterEqual(report['captured'],board['latest_check']['created'])
            self.assertEqual(report['entries'][self.card['item_id']]['label'],'新增入选')
            self.assertEqual([p['item_id'] for p in report['items']],['1000001'])
            self.assertEqual([p['item_id'] for p in board['ranked']],['1000003'])
        with patch.object(service,'read_platform',side_effect=AssertionError('不应访问闲鱼')):
            _,result=service.check_candidates(1,market.DEFAULT,None,'acct',[self.card],None,lambda m:None)
            self.assertEqual(result['reused'],1)
