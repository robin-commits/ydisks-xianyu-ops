import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import service
import today
from heat_history import DAY, HOUR
from test_heat_history import item


class TodayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db = patch.object(service,'DATABASE',str(Path(directory.name)/'db'))
        db.start()
        self.addCleanup(db.stop)
        service.setup()
        self.now = 1800000000

    def test_exact_spans_acceleration_streak_and_missing_denominator(self):
        samples = [dict(item(want_count=w,collect_count=c,browse_count=v),at=self.now-day*DAY)
                   for day,w,c,v in [(3,20,3,85),(2,19,5,95),(1,22,8,100),(0,30,10,120)]]
        trend=today.features(samples,self.now)
        self.assertEqual((trend['wants'],trend['acceleration'],trend['streak'],trend['collections'],trend['intent']),(8,5,2,2,.4))
        self.assertIsNone(today.features(samples,self.now+19*HOUR))
        samples[-2]['browse_count']=120
        samples[-2]['collect_count']=None
        partial=today.features(samples[-2:],self.now)
        self.assertEqual((partial['intent'],partial['collections'],partial['acceleration']),(None,None,None))
        samples[-2]['at']=self.now-11*HOUR
        self.assertIsNone(today.features(samples,self.now))

    def test_action_uses_only_qualified_unpublished_local_items(self):
        with service.db() as conn:
            for uid in (1,2):
                for n in range(100000,100019):
                    product=item(n,title=hex(n*2654435761)+' PDF',price='12' if n==100017 else '2',description='普通文件' if n==100016 else '百度网盘发货')
                    at=self.now-(11*HOUR if n==100015 else DAY)
                    service.store_reading(conn,uid,product,at,'分享导入',service.DEFAULT,True)
                    service.store_reading(conn,uid,dict(product,want_count=10+n-100000),self.now,'手动复查',service.DEFAULT)
            published=[dict(item='100018',row_status='success',target_item='800000'),
                       dict(item='100014',row_status='failed',target_item='')]
            with patch.object(service.time,'time',return_value=self.now),patch.object(service,'listing_results',return_value=published),patch.object(service,'read_platform') as read:
                board=service.action(conn,1,dict(action='today'))
                read.assert_not_called()
                self.assertEqual(board['counts'],dict(pool=19,qualified=14,published=1,flat=1,insufficient=1,excluded=2))
                self.assertEqual([r['item_id'] for r in board['items']],[str(n) for n in range(100014,100004,-1)])
                self.assertEqual(board['items'][0]['trend']['score'],55)
                self.assertEqual(service.action(conn,3,dict(action='today'))['items'],[])

    def test_each_score_component_has_the_agreed_weight(self):
        self.assertEqual(today.WEIGHTS,dict(wants=35,acceleration=20,streak=15,collections=15,intent=10,total=5))
        for key,weight in today.WEIGHTS.items():
            row=dict(item_id='100001',trend={name:int(name==key) for name in today.WEIGHTS})
            row['trend']['end']=self.now
            self.assertEqual(today.rank([row])[0]['trend']['score'],weight)
