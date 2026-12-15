import tempfile
import unittest
from unittest.mock import patch
from collections import Counter
from pathlib import Path
import service, explore, today, market
from test_heat_history import item
from heat_history import DAY,HOUR

class ExploreTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now=1800000000
        for mock in (patch.object(service,'DATABASE',str(Path(folder.name)/'db')),patch.object(service.time,'time',return_value=self.now),patch.object(service.time,'sleep')):
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()

    def test_short_single_and_six_days(self):
        row=dict(item(),at=self.now)
        self.assertIsNone(today.features([dict(row,at=self.now-6*DAY),row],self.now))
        self.assertIsNone(today.early([dict(row,at=self.now-6*DAY),row],self.now))
        self.assertIsNone(today.early([row],self.now)['wants'])
        self.assertIsNone(today.early([dict(row,want_count=9)],self.now))
        self.assertEqual(today.early([dict(row,at=self.now-2*HOUR,want_count=5),row],self.now)['wants'],5)

    def test_buckets_ignore_undo_and_owner(self):
        with service.db() as c:
            for i,title in enumerate(['测绘','绣花','跳舞','演出','节气','健身','露营','彩灯','配音','宠物']):
                p=item(100000+i,title=title+'电子文档',want_count=20-i)
                if i not in (5,6,7):
                    with patch.object(service.time,'time',return_value=self.now-4*DAY):
                        service.store_reading(c,1,dict(p,want_count=1),self.now-4*DAY,'首页采集',market.DEFAULT)
                    service.store_reading(c,1,dict(p,want_count=1),self.now-DAY,'复查',market.DEFAULT)
                service.store_reading(c,1,p,self.now,'首页采集',market.DEFAULT)
            board=service.action(c,1,dict(action='today'))
            self.assertEqual(board['discovered'],3)
            self.assertEqual(Counter(p['bucket'] for p in board['items']),{'高增长':5,'潜力新品':3,'探索推荐':2})
            key=board['items'][0]['item_id']
            req=dict(action='ignore',item=key,ignored=True)
            with self.assertRaises(ValueError):
                service.action(c,2,req)
            service.action(c,1,req)
            self.assertNotIn(key,[r['item_id'] for r in service.action(c,1,dict(action='today'))['items']])
            self.assertTrue(any(r['ignored'] for r in service.action(c,1,dict(action='library'))['items']))
            service.action(c,1,dict(req,ignored=False))
            self.assertEqual(len(service.action(c,1,dict(action='today'))['items']),10)

    def test_discovery_is_bounded_and_rotates(self):
        with service.db() as c:
            service.store_reading(c,1,item(),self.now,'首页采集',market.DEFAULT)
            self.assertIsNone(explore.seed(c,2,market.DEFAULT,self.now))
        def read(uid,mode,**args):
            if mode=='recommendations':
                self.assertEqual(args['explore'],dict(seller='100002',item='100001'))
                return 'acct',[dict(item(i),origin='seller' if i<300000 else 'related') for i in list(range(200000,200010))+list(range(300000,300010))],None
            return 'acct',[item(int(i),description='百度网盘链接' if i.startswith('2') else '夸克网盘发货') for i in args['ids']],None
        with patch.object(service,'read_batch',side_effect=read) as mocked:
            self.assertEqual(service.collect_sample(1,market.DEFAULT,'acct')[1],'done')
            self.assertEqual(mocked.call_count,8)
        with service.db() as c:
            self.assertEqual(c.execute('select count(*) from selection_origins where source="卖家主页"').fetchone()[0],10)
            self.assertNotEqual(explore.seed(c,1,market.DEFAULT,self.now)['seller'],'100002')
            self.assertEqual(service.action(c,1,dict(action='library'))['total'],11)

    def test_feedback_and_duplicates(self):
        def rows():
            return [dict(item_id=str(n),_identity=today.identity(title),_seller=str(n),_recent=False,_novel=True,trend=dict(score=50,end=1,wants=1)) for n,title in enumerate(['办公表格','编织纸样','编织纸样自动发货'])]
        self.assertEqual([p['item_id'] for p in today.select(rows(),{'手工':5})],['1','0'])
        self.assertEqual([p['item_id'] for p in today.select(rows(),{'手工':-3})],['0','1'])

    def test_reassign_outside_price_budget_and_keep_two_spot_checks(self):
        home=[dict(item_id=str(100000+i),title='普通商品',price='99') for i in range(16)]
        home.append(dict(item_id='100099',title='图纸',price='1'))
        more=[dict(item_id=str(200000+i),title='表格模板'+str(i),price='1',origin='related' if i%2 else 'seller') for i in range(18)]
        cards=home+more
        picked,origins=explore.plan(cards,[r['item_id'] for r in cards],market.DEFAULT)
        self.assertEqual(len(picked),len(set(picked)))
        self.assertLessEqual(len(picked),len(home)+6)
        self.assertEqual(sum(k.startswith('2') for k in picked),18)
        self.assertIn('100099',picked)
        self.assertGreaterEqual(sum(k.startswith('1') for k in picked),3)
        self.assertEqual(set(origins.values()),{'商品关联','首页采集','卖家主页'})

    def test_verified_sales_and_refunds_drive_leads(self):
        with service.db() as c:
            for key,title in [(100001,'编织纸样'),(100002,'合同模板')]:
                service.store_reading(c,1,item(key,title=title,want_count=999 if key==100001 else 8),self.now,'首页采集',market.DEFAULT)
            deals=[dict(item='100001',paid=1,uncertain=0,gross=100,refunds=100),dict(item='100002',paid=1,uncertain=0,gross=100,refunds=0)]
            paid,proven,known=explore.demand(c,1,deals)
            self.assertEqual(paid,{'100002'})
            self.assertEqual(explore.seed(c,1,market.DEFAULT,self.now,paid)['item'],'100002')
            cards=[dict(item_id='100003',origin='seller',title='手工纸样'),dict(item_id='100004',origin='seller',title='财务表格')]
            self.assertEqual(explore.plan(cards,['100003','100004'],market.DEFAULT,proven,known)[0][0],'100004')

    def test_interest_is_not_a_measurement(self):
        from sample_board import cards_from_links,board_key
        card=cards_from_links([dict(url='https://www.goofish.com/item?id=900000',text='纸样 ¥1 1.2万人想要')])[0]
        self.assertEqual(card['interest'],12000)
        self.assertNotIn('want_count',card)
        a=item(100001,want_count=50,collect_count=1,browse_count=1000)
        b=item(100002,want_count=49,collect_count=45,browse_count=800)
        self.assertLess(board_key(b,market.HEAT_METRICS),board_key(a,market.HEAT_METRICS))
        c=item(100003,want_count=920,collect_count=2,browse_count=1100)
        self.assertLess(board_key(c,market.HEAT_METRICS),board_key(b,market.HEAT_METRICS))
        self.assertLess(board_key(b,('collect_count','want_count','browse_count')),board_key(c,('collect_count','want_count','browse_count')))

    def test_only_current_round_is_paginated_even_when_older_items_grow(self):
        with service.db() as c:
            for i in range(14):
                p=item(100000+i,title=hex((i+1)*2654435761)+' PDF',want_count=2)
                service.store_reading(c,1,p,self.now-DAY,'首页采集',market.DEFAULT,current=i<11)
                service.store_reading(c,1,dict(p,want_count=30+i),self.now,'复查',market.DEFAULT)
            service.store_reading(c,1,item(500000,title='单次观测 PDF',want_count=3000),self.now,'首页采集',market.DEFAULT)
            c.execute('INSERT INTO sample_status VALUES(?,?)',(1,self.now))
            c.execute('INSERT INTO sample_collection_counts VALUES(?,?,?,?,?,?)',(1,self.now,80,23,20,11))
            first=service.state(c,1)
            second=service.action(c,1,dict(action='sample_page',page=2))
            self.assertNotIn('combined',first)
            rows=first['sample_board']['items']+second['sample_board']['items']
            self.assertEqual(len(rows),11)
            self.assertEqual({r['item_id'] for r in rows},{str(100000+i) for i in range(11)})
            self.assertTrue(all('trend' not in r for r in rows))
            self.assertEqual(second['sample_board']['collection_counts']['ranked'],11)
            self.assertEqual(service.state(c,2)['sample_board']['total'],0)
            self.assertEqual(service.state(c,1,21)['sample_board']['page'],2)
            c.execute("UPDATE collection_history SET current=0 WHERE uid=1 AND item='100000'")
            page=service.state(c,1,2)['sample_board']
            self.assertEqual((page['page'],len(page['items'])),(1,10))
            self.assertNotIn('100000',[r['item_id'] for r in page['items']])

    def test_empty_round_never_backfills_same_day_or_growth(self):
        with service.db() as c:
            for i in range(3):
                with patch.object(service.time,'time',return_value=self.now-i*DAY):
                    service.store_reading(c,1,item(100000+i),self.now-i*DAY,'首页采集',market.DEFAULT,current=True)
                    c.execute('INSERT INTO selection_origins VALUES(?,?,?,?)',(1,str(100000+i),'首页采集',self.now-i*DAY))
            service.store_reading(c,1,item(100001,want_count=500),self.now,'复查',market.DEFAULT)
            self.assertTrue(service.action(c,1,dict(action='today'))['items'])
            self.assertEqual(service.state(c,1)['sample_board']['total'],3)
        with patch.object(service,'read_batch',return_value=('acct',[],None)):
            self.assertEqual(service.collect_sample(1,market.DEFAULT)[1],'done')
        with service.db() as c:
            board=service.state(c,1)
            self.assertEqual(board['sample_board']['collection_counts']['ranked'],0)
            self.assertNotIn('combined',board)
            self.assertEqual(board['sample_board']['items'],[])
            self.assertEqual(board['history_total'],3)
            self.assertEqual(service.action(c,1,dict(action='sample_page',page=2))['sample_board']['total'],0)
            deals=[dict(item='999999',title='财务表格',paid=1,gross=100,refunds=0,uncertain=0)]
            self.assertEqual(explore.demand(c,1,deals)[1][0][1],'办公')

    def test_leads_follow_sales_keep_distinct_topics_and_respect_cooldown(self):
        with service.db() as c:
            rows = [item(100010,title='会计表格',want_count=2),
                    item(100020,title='合同模板',want_count=10000),
                    item(100030,title='钩针纸样',want_count=600),
                    item(100040,title='古筝曲谱',want_count=20),
                    item(100050,title='编程脚本',seller_id='100011'),
                    item(100060,title='摄影滤镜',want_count=20000)]
            for r in rows:
                service.store_reading(c,1,r,self.now,'首页采集',market.DEFAULT)
            c.execute('INSERT INTO selection_ignored VALUES(1,"100060",?)',(self.now,))
            c.execute('INSERT INTO selection_probes VALUES(1,"100031","100030",?,0,0)',(self.now-6*HOUR,))
            leads=explore.seeds(c,1,market.DEFAULT,self.now,{'100010'})
            self.assertEqual(leads[0]['item'],'100010')
            self.assertEqual({r['item'] for r in leads[1:]},{'100030','100040'})
            self.assertEqual(len({r['seller'] for r in leads}),3)
            for r in leads:
                c.execute('INSERT OR REPLACE INTO selection_probes VALUES(1,?,?,?,0,0)',
                          (r['seller'],r['item'],self.now))
            again=explore.seeds(c,1,market.DEFAULT,self.now+6*HOUR-1,{'100010'})
            self.assertEqual(again,[dict(item='100020',seller='100021')])
            self.assertEqual(explore.seeds(c,2,market.DEFAULT,self.now),[])

    def test_sold_topic_survives_missing_original_but_refunds_and_uncertain_do_not(self):
        with service.db() as c:
            for key,title in [(100001,'游戏攻略'),(100002,'办公表格'),(100003,'钩针纸样')]:
                service.store_reading(c,1,item(key,title=title),self.now,'首页采集',market.DEFAULT)
            outcomes=[dict(item='900001',title='简历模板',paid=1,gross=100,refunds=25,uncertain=0),
                      dict(item='900002',title='游戏攻略',paid=1,gross=100,refunds=100,uncertain=0),
                      dict(item='900003',title='编织指南',paid=1,gross=100,refunds=0,uncertain=1)]
            paid,proven,_=explore.demand(c,1,outcomes)
            self.assertEqual(paid,{'900001'})
            self.assertEqual(len(proven),1)
            self.assertEqual(explore.seeds(c,1,market.DEFAULT,self.now,paid,proven)[0]['item'],'100002')

    def test_balanced_interleaved_budget_reassigns_missing_origins(self):
        cards=[dict(item_id=str(start+i),origin=o,price='1',title='电子版'+str(i))
               for o,start in [('seller',100000),('related',200000),('home',300000)] for i in range(45)]
        def plan(rows,leads):
            ids=[c['item_id'] for c in rows]
            picked,origins=explore.plan(rows,ids,market.DEFAULT,lead_count=leads)
            self.assertEqual(len(set(picked)),len(picked))
            self.assertLessEqual(len(picked)+2*leads+1,41)
            return [origins[i] for i in picked]
        for leads in (1,2,3):
            order=plan(cards,leads)
            self.assertEqual(len(order),40-2*leads)
            self.assertEqual(Counter(order[:20]),{'卖家主页':9,'商品关联':7,'首页采集':4})
            self.assertEqual(set(order[:3]),set(explore.SOURCES.values()))
        self.assertEqual(plan(cards[:45],3),['卖家主页']*34)
        self.assertEqual(plan([],0),[])

    def test_price_spot_checks_are_shared_and_never_displace_in_range(self):
        rows=[dict(item_id=str(100000+i),origin=o,price='99',title='PDF')
              for i,o in enumerate(list(explore.SOURCES)*12)]
        for i in range(38):
            picked,_=explore.plan(rows,[r['item_id'] for r in rows],market.DEFAULT,lead_count=3)
            self.assertEqual(len(picked),min(34,i+2))
            self.assertEqual(sum(k.startswith('2') for k in picked),min(i,34))
            rows.append(dict(item_id=str(200000+i),origin='related',price='1' if i else '',title='手工图解'))

    def test_feedback_is_scoped_smoothed_and_expires(self):
        rows=[dict(item_id=str(start+i),origin=o,lead=lead) for start,o,lead in
              [(100000,'seller','a'),(200000,'related','b'),(300000,'home','')] for i in range(30)]
        with service.db() as c:
            self.assertEqual(explore.feedback(c,1,market.DEFAULT,self.now),(explore.BASE_SHARES,{}))
            # 同一条重复返回仅计一次，未取详情的项目不计入分母。
            explore.save_feedback(c,1,market.DEFAULT,self.now,rows,rows[:82]+[rows[0]],
                                  {r['item_id'] for r in rows[:20]})
            self.assertEqual(tuple(c.execute('select sum(checked),sum(ranked) from selection_yields').fetchone()),(82,20))
        service.setup()
        with service.db() as c:
            w,q=explore.feedback(c,1,market.DEFAULT,self.now)
            self.assertGreater(w['seller'],.45)
            self.assertGreater(q['a'],q['b'])
            self.assertAlmostEqual(sum(w.values()),1)
            self.assertGreater(w['home'],.1)
            ids=[r['item_id'] for r in rows]
            mix=explore.plan(rows,ids,market.DEFAULT,shares=w,lead_count=3)[1]
            self.assertGreater(Counter(mix.values())['卖家主页'],15)
            for uid,opts,t in [(2,market.DEFAULT,self.now),(1,dict(market.DEFAULT,maximum='15'),self.now),
                               (1,market.DEFAULT,self.now+7*DAY+1)]:
                self.assertEqual(explore.feedback(c,uid,opts,t),(explore.BASE_SHARES,{}))

    def test_collection_learns_only_ranked_across_pages_and_finds_next_sellers(self):
        with service.db() as c:
            for i in range(3):
                service.store_reading(c,1,item(100000+i),self.now-DAY,'首页采集',market.DEFAULT,current=True)
        def read(uid,mode,**job):
            self.assertEqual(job['expected_account'],'act')
            if mode=='recommendations':
                seeds=job['explore']
                self.assertEqual(len(seeds),3)
                return 'act',[dict(item_id=str(200000+i),origin='related',price='1',title='新主题',
                                   lead=seeds[i%3]['seller']) for i in range(18)],None
            return 'act',[item(int(key),description='夸克网盘发货' if key=='200003' else '百度网盘发货',
                               want_count=None if key=='200002' else 10) for key in job['ids']],None
        with patch.object(service,'read_batch',side_effect=read):
            self.assertEqual(service.collect_sample(1,market.DEFAULT,'act')[1],'done')
        with service.db() as c:
            self.assertEqual(tuple(c.execute('select count(*),sum(checked),sum(ranked) from selection_yields').fetchone()),(3,18,16))
            self.assertEqual(tuple(c.execute('select count(*),sum(related_cards) from selection_probes').fetchone()),(3,18))
            self.assertEqual(service.state(c,1)['sample_board']['collection_counts']['ranked'],16)
            self.assertTrue(all(r['seller'].startswith('2') for r in explore.seeds(c,1,market.DEFAULT,self.now)))
            self.assertEqual(c.execute("select sum(current) from collection_history where item like '1%'").fetchone()[0],0)
