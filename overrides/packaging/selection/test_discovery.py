import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import discovery
import market
import service


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = patch.object(service,'DATABASE',str(Path(temp.name)/'discover.db'))
        config.start()
        self.addCleanup(config.stop)
        service.setup()

    def plan(self, uid=1, **options):
        with service.db() as db:
            return discovery.make_plan(db,uid,market.strategy(options))

    def test_cold_rotation_and_price_user_isolation(self):
        first = self.plan()
        self.assertEqual(len(first),8)
        self.assertTrue({'软件工具','AI 素材','电子书','跨领域探索'} <= {r['topic'] for r in first})
        service.setup()
        second = self.plan(maximum='5.00')
        self.assertTrue({r['term'] for r in first}.isdisjoint(r['term'] for r in second))
        self.assertEqual({r['topic'] for r in first+second},set(market.CATEGORIES))
        self.assertEqual(self.plan(2),first)
        self.assertEqual(self.plan(minimum='2'),first)
        self.assertEqual(self.plan(keyword='  摄影 PDF '),[dict(term='摄影 PDF',source='custom')])
        single = self.plan(topics=['手工图纸'])
        self.assertEqual([r['topic'] for r in single],['手工图纸'])

    def test_evidence_and_allocation(self):
        first = self.plan()
        for index,entry in enumerate(first):
            title = '谐音梗挑战游戏PPT' + str(index)
            cards=[dict(title=title,seller_nick=seller,labels=[dict(group='r3',text=f'{wants}人想要')])
                   for seller,wants in [('甲',30),('甲',99),('乙',5)]]
            with service.db() as db:
                summary=discovery.learn(db,1,market.DEFAULT,entry,cards)
                self.assertEqual(summary,dict(sellers=2,top_wants=[99,5]))
                self.assertEqual(db.execute('SELECT support FROM discovery_terms WHERE term=?',(entry['term'],)).fetchone()[0],5)
        # 为每个主题输入可区分的实际标题词。
        for entry in first:
            cards=[dict(title=entry['topic']+'活动模板',seller_nick=name,labels=[dict(group='r3',text='8人想要')]) for name in ('甲','乙')]
            with service.db() as db:discovery.learn(db,1,market.DEFAULT,entry,cards)
        second=self.plan()
        self.assertEqual(Counter(r['source'] for r in second),dict(history=3,title=3,scene=2))
        self.assertEqual(len({r['term'] for r in second}),8)
        self.assertTrue(all('模板' in r['term'] or '谐音梗' in r['term'] for r in second if r['source']=='title'))

    def test_one_seller_does_not_create_history(self):
        entry=self.plan(topics=['生活指南'])[0]
        cards=[dict(title='旅行地图模板',seller_nick='同名',labels=[dict(group='r3',text='203人想要')])]*5
        with service.db() as db:
            discovery.learn(db,1,market.DEFAULT,entry,cards)
            self.assertEqual(db.execute('SELECT support FROM discovery_terms WHERE term=?',(entry['term'],)).fetchone()[0],0)

    def test_saved_all_and_individual_directions(self):
        import json
        old=dict(market.DEFAULT, topics=list(market.LEGACY_TOPICS), weekdays=[1])
        with service.db() as db:
            db.execute('PRAGMA user_version=1')
            db.execute('INSERT INTO config VALUES(?,?)',(1,json.dumps(old)))
            db.execute('INSERT INTO schedules VALUES(?,?,?,1)',(1,'all',json.dumps(old)))
            db.execute('INSERT INTO schedules VALUES(?,?,?,1)',(1,'subset',json.dumps(dict(old,topics=['设计素材']))))
            service.enqueue(db,1,'search',old)
        service.setup()
        with service.db() as db:
            board=service.state(db,1)
            self.assertEqual(set(board['options']['topics']),set(market.CATEGORIES))
            self.assertEqual(set(board['schedules'][0]['options']['topics']),set(market.CATEGORIES))
            self.assertEqual(board['schedules'][1]['options']['topics'],['设计素材'])
            self.assertEqual(set(json.loads(db.execute('SELECT args FROM jobs').fetchone()[0])['topics']),set(market.CATEGORIES))
        for topic in ('软件工具','AI 素材','电子书','跨领域探索'):
            self.assertEqual(self.plan(topics=[topic])[0]['topic'],topic)

    def test_real_category_source_only_for_cross_domain_and_matching_budget(self):
        with service.db() as db:
            service.upsert(db,1,dict(item_id='1234567',category='设计素材/源文件',title='婚礼请柬 PDF',price='2'),False)
            service.upsert(db,1,dict(item_id='1234568',category='无关类目',title='宠物训练 PDF',price='10'),False)
        entry=self.plan(topics=['跨领域探索'])[0]
        self.assertEqual((entry['source'],entry['term']),('category','设计素材/源文件'))
        self.assertEqual(self.plan(topics=['电子书'])[0]['topic'],'电子书')
        self.assertEqual(self.plan(2,topics=['跨领域探索'])[0]['source'],'scene')
