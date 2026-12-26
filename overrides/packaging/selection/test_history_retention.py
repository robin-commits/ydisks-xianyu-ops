"""历史容量、热度口径与复查时序回归。不请求平台。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import heat_history as heat
import sample_board as sample
import service
from test_heat_history import item


class HistoryRetentionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        temporary = patch.object(service, 'DATABASE', str(Path(directory.name)/'selection.db'))
        temporary.start()
        self.addCleanup(temporary.stop)
        service.setup()
        self.now = 1800000000
        self.db = sqlite3.connect(service.DATABASE)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)

    def add(self, key, *, age=12, uid=1, current=0, watched=0, available=1):
        first = self.now - age*heat.DAY
        self.db.execute('INSERT INTO collection_history VALUES(?,?,?,?,?,?)',
                        (uid, key, self.now, '{}', first, current))
        self.db.execute('INSERT INTO heat_entities(uid,item,title,available,watched) VALUES(?,?,?,?,?)',
                        (uid, key, '资料', available, watched))

    def reading(self, key, hours, wants=10, collects=2, views=80):
        self.db.execute("INSERT INTO heat_samples VALUES(1,?,?,?,?,?,'detail')",
                        (key, self.now-hours*heat.HOUR, wants, collects, views))

    def prune(self, limit, published=(), now=None):
        with patch.object(sample, 'HISTORY_LIMIT', limit):
            sample.prune_history(self.db, 1, now or self.now, lambda *_: set(published))
        return {r[0] for r in self.db.execute('SELECT item FROM collection_history WHERE uid=1')}

    def test_capacity_uses_exact_history_tab_scope(self):
        for i in range(510):
            self.add(str(i), current=int(i>=500))
        self.db.execute("INSERT INTO sample_duplicates VALUES(1,'0','3',0)")
        self.db.execute("INSERT INTO selection_removed VALUES(1,'1','target','failed',0)")
        self.add('2',uid=2)
        self.add('extra-a')
        self.add('extra-b')
        self.assertEqual(len(self.prune(500)),512)
        self.assertEqual(sample.history(self.db,1,1)['total'],500)
        self.add('extra-c')
        kept = self.prune(500)
        self.assertEqual(len(kept),512)
        self.assertTrue({'0','1',*(str(i) for i in range(500,510))} <= kept)
        self.assertEqual(sample.history(self.db,1,1)['total'],500)
        self.assertEqual(sample.history(self.db,2,1)['total'],1)
        self.assertEqual(self.prune(500),kept)

    def test_never_sacrifice_protected_items_even_if_over_limit(self):
        self.add('watch',watched=1,available=0)
        self.add('new',age=6)
        self.add('edge',age=7)
        self.add('listed')
        self.add('old')
        self.assertEqual(self.prune(1,['listed']),{'listed','watch','new','edge'})
        self.assertEqual(self.prune(1,['listed'],self.now+2*heat.DAY),{'listed','watch'})

    def test_windows_match_rising_including_short_and_missing_samples(self):
        self.add('test')
        for hour, value in [(168,3), (74,6), (70,8), (11,10), (0,17)]:
            self.reading('test',hour,value)
        by_item = heat.recent_samples(self.db,1,self.now)
        windows = heat.state(self.db,1,self.now)['windows']
        for days in heat.WINDOWS:
            self.assertEqual(heat.values(by_item['test'], days, self.now),
                             windows[str(days)][0]['change'])
        self.assertEqual([windows[str(d)][0]['change']['want_count']['delta']
                          for d in heat.WINDOWS],[7,9,14])
        self.assertTrue(all(not heat.values(by_item['test'],d,self.now+19*heat.HOUR)
                            for d in heat.WINDOWS))

    def test_each_window_can_rescue_a_listing(self):
        # 周净增都不为正时，昨天触底反弹和三天反弹仍然有价值。
        for key, wants in [('a-flat',[20,20,20,20]), ('b-day',[25,25,11,20]),
                           ('c-three',[25,11,25,20]), ('d-week',[11,25,25,20])]:
            self.add(key)
            for hours,value in zip((168,72,24,0),wants):
                self.reading(key,hours,value)
        self.add('e-short')
        self.reading('e-short',4,11)
        self.reading('e-short',0,12)
        self.assertEqual(self.prune(4),{'b-day','c-three','d-week','e-short'})

    def test_missing_not_flat_and_no_double_count(self):
        for key in ['unknown','flat','short','long','stale','gone']:
            self.add(key,available=int(key!='gone'))
        for key in ['flat','long','stale','gone']:
            self.reading(key,168)
        self.reading('flat',0)
        self.reading('long',0,14)
        self.reading('long',24,14)
        self.reading('long',72,14)
        self.reading('short',6)
        self.reading('short',0,12)
        self.reading('gone',0,9999)
        self.reading('stale',36,9999)
        self.reading('unknown',0)
        self.assertEqual(self.prune(4),{'short','long','unknown','stale'})
        self.assertEqual(self.prune(2),{'short','long'})
        self.assertEqual(self.prune(1),{'long'})

    def test_recency_tie_and_signal_order(self):
        for key in ['a-week','z-day','saves','views']:
            self.add(key)
            self.reading(key,168)
        self.reading('a-week',24,15)
        self.reading('a-week',0,15)
        self.reading('z-day',24,10)
        self.reading('z-day',0,15)
        self.reading('saves',0,10,500)
        self.reading('views',0,10,2,9999)
        self.assertEqual(self.prune(3),{'a-week','z-day','saves'})
        self.assertEqual(self.prune(2),{'a-week','z-day'})
        self.assertEqual(self.prune(1),{'z-day'})

    def test_review_collects_all_batches_before_pruning(self):
        with patch.object(service.time,'time',return_value=self.now-10*heat.DAY):
            for n in range(100000,100006):
                service.store_reading(self.db,1,item(n),self.now-10*heat.DAY,'首页采集',service.DEFAULT)
                self.reading(str(n),168)
        self.db.commit()
        def read(uid,**job):
            self.assertEqual(sample.history(self.db,1,1)['total'],6)
            return 'test',[item(int(k),want_count=30 if k=='100005' else 10) for k in job['ids']],None
        with patch.object(sample,'HISTORY_LIMIT',5),patch.object(service.time,'time',return_value=self.now), \
             patch.object(service.time,'sleep'),patch.object(service,'read_batch',side_effect=read), \
             patch.object(sample,'prune_history',wraps=sample.prune_history) as prune:
            self.assertEqual(service.review_heat(1,False)[1],'done')
            self.assertEqual(prune.call_count,1)
        self.assertEqual(sample.history(self.db,1,1)['total'],5)
        self.assertTrue(self.db.execute("SELECT 1 FROM collection_history WHERE item='100005'").fetchone())

    def test_pause_does_not_rank_a_partial_refresh(self):
        with patch.object(service.time,'time',return_value=self.now-8*heat.DAY):
            for n in range(100000,100006):
                service.store_reading(self.db,1,item(n),self.now-8*heat.DAY,'首页采集',service.DEFAULT)
        self.db.commit()
        with patch.object(sample,'HISTORY_LIMIT',5), patch.object(service.time,'time',return_value=self.now), \
             patch.object(service,'read_batch',return_value=('test',[item(100000)],'已暂停复查')), \
             patch.object(sample,'prune_history',wraps=sample.prune_history) as prune:
            message, _ = service.review_heat(1,False)
            self.assertIn('已暂停复查',message)
            prune.assert_not_called()
        self.assertEqual(sample.history(self.db,1,1)['total'],6)

    def test_no_stale_growth_and_long_lapse_first(self):
        self.add('unavailable',available=0)
        self.add('quiet')
        self.add('old')
        self.add('partial')
        self.reading('quiet',168)
        self.reading('quiet',0)
        self.reading('old',8*24,500)
        self.reading('partial',24)
        self.reading('partial',0,9)
        self.assertEqual(self.prune(3),{'old','quiet','partial'})
        self.assertEqual(self.prune(2),{'quiet','partial'})
        self.assertEqual(self.prune(1),{'partial'})

    def test_measured_gains_stay_separate_across_windows(self):
        self.add('test')
        self.reading('test',168,30)
        self.reading('test',72,15)
        self.reading('test',24,10)
        self.reading('test',0,20)
        samples = heat.recent_samples(self.db,1,self.now)['test']
        self.assertEqual(heat.retention_signal(samples,self.now)[1], (10,10,5,0))
        # 最后一次实测缺失后，不借用上一次的想要热度。
        self.reading('test',-1,None)
        samples = heat.recent_samples(self.db,1,self.now+heat.HOUR)['test']
        self.assertEqual(heat.retention_signal(samples,self.now+heat.HOUR), (3,))
