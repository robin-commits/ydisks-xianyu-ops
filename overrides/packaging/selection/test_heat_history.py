import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import heat_history as hist
import service

def item(n=100001, **data):
    return dict(dict(item_id=str(n), title='模板 PDF',status='在线',price='2',price_kind='fixed',seller_id=str(n+1),
                     category='设计素材',want_count=10,collect_count=5,browse_count=90),**data)

class HeatHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(self.enter(service,'DATABASE',str(Path(directory.name)/'db')))
        service.setup()
        self.now = int(time.time())

    def enter(self,obj,name,value):
        mock = patch.object(obj,name,value)
        mock.start()
        return mock.stop

    def test_window_observations_are_real_and_sort_signed_deltas(self):
        with service.db() as c:
            for n in (100001,100002):
                for days in (1,3,7):
                    hist.observe(c,1,item(n),self.now-days*hist.DAY,'detail')
                hist.observe(c,1,item(n,want_count=31 if n==100002 else 20,collect_count=2),self.now,'detail')
            board=hist.state(c,1,self.now)
            for key in ('1','3','7'):
                first,second=board['windows'][key]
                self.assertEqual((first['item'],first['rising_sellers']),('100002',2))
                self.assertEqual(second['change']['want_count']['delta'],10)
                self.assertEqual(second['change']['collect_count']['delta'],-3)
                self.assertEqual(second['change']['browse_count']['delta'],0)
            hist.observe(c,1,item(labels=[{'group':'r3','text':'1.2万人想要'}]),self.now+1,'card')
            hist.observe(c,1,item(labels=[{'group':'r3','text':'24人想要'}]),self.now+2,'card')
            updated=next(r for r in hist.state(c,1,self.now+2)['windows']['1'] if r['item']=='100001')
            self.assertEqual(set(updated['change']),{'want_count'})
            self.assertEqual(updated['samples'],5)
            self.assertEqual(updated['change']['want_count']['delta'],14)
            self.assertFalse(hist.state(c,2,self.now)['windows']['1'])

    def test_missing_baseline_and_stale_latest_never_rank_as_today(self):
        with service.db() as c:
            hist.observe(c,1,item(),self.now-3*hist.DAY,'detail')
            hist.observe(c,1,item(want_count=30),self.now,'detail')
            hist.watch(c,1,'100001',True)
            b=hist.state(c,1,self.now)
            self.assertFalse(b['windows']['1'][0]['change'])
            self.assertEqual(b['windows']['3'][0]['change']['want_count']['delta'],20)
            self.assertFalse(hist.state(c,1,self.now+2*hist.DAY)['windows']['3'][0]['change'])

    def test_seed_time_and_cache_rules(self):
        with service.db() as c:
            for row in [item(detail_checked_at=self.now,detail_reused=True),item(100002),item(100003,detail_checked_at=self.now-1)]:
                service.upsert(c,1,row,False)
            c.execute('PRAGMA user_version=2')
        service.setup()
        service.setup()
        with service.db() as c:
            self.assertEqual([tuple(r) for r in c.execute('SELECT item,want_count,collect_count FROM heat_samples ORDER BY item')],
                             [('100001',None,5),('100003',10,5)])

    def test_schedules_and_observation_limits(self):
        now = dt.datetime(2026,12,10,9,6,tzinfo=service.SHANGHAI)
        rows=[item(100001+n,want_count=10+n,description="百度网盘发货") for n in range(12)]
        with service.db() as c:
            service.save_board(c,1,{},rows)
            hist.set_enabled(c,1,True,int(now.timestamp())-3600)
            before=hist.watched(c,1)
            self.assertEqual(before,[r['item_id'] for r in rows[2:]])
            hist.watch(c,1,'100001',True)
            self.assertEqual([r['item'] for r in hist.candidate_page(c,1,1)['items']],['100001'])
            hist.prioritize(c,1,'100001',before[0])
            self.assertIn(before[0],[r['item'] for r in hist.candidate_page(c,1,1)['items']])
            self.assertEqual(len(hist.watched(c,1)),10)
            hist.prioritize(c,1,before[0],'100001')
            service.schedule(c,now)
            service.schedule(c,now)
            self.assertEqual(c.execute("SELECT count(*) FROM jobs WHERE kind='review_heat'").fetchone()[0],1)
            self.assertEqual(hist.due(c,now.replace(hour=21)),[(1,'heat 2026-12-10 21:00')])
            self.assertEqual(hist.due(c,now.replace(hour=13)),[])
            hist.set_enabled(c,1,False,int(now.timestamp()))
            self.assertFalse(hist.due(c,now.replace(hour=21)))
            hist.watch(c,1,before[0],False)
            hist.watch(c,1,'100001',True)
        calls=[]
        def read(uid,**kw):
            calls.append(kw)
            return 'current',[item(int(kw['ids'][0]))],'闲鱼限制了云端访问'
        with patch.object(service,'read_batch',side_effect=read):
            self.assertEqual(service.review_heat(1,False)[1],'partial')
            self.assertEqual(service.review_heat(1,True)[1],'done')
            self.assertEqual(len(calls),1)
        with service.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM heat_samples').fetchone()[0],1)

if __name__=='__main__':
    unittest.main()
