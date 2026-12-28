"""使用模拟详情、成交和会话测试新选品路径，全程不访问平台。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import explore
import market
import opportunity as op
import sample_board as board
import service
from heat_history import DAY, HOUR
from test_heat_history import item

NOW = 1800000000


def history(seller, delta, previous=0, *, lag=0, age=4):
    points = [(2,20), (1,20+previous), (0,20+previous+delta)]
    return (seller,NOW-age*DAY,[dict(at=NOW-n*DAY-lag,want_count=w,collect_count=None,browse_count=None)
                               for n,w in points])


class OpportunityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.main = (folder/'orders.db').as_uri()+'?mode=ro'
        self.path = folder/'orders.db'
        for mock in (patch.object(service,'DATABASE',str(folder/'selection.db')),
                     patch.object(service,'PUBLISH_DATABASE',self.main),
                     patch.object(service.time,'sleep'),patch.object(service.time,'time',return_value=NOW)):
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()

    def test_topics_and_matching_do_not_use_generic_ads_or_year_alone(self):
        self.assertEqual(op.topic('【秒发】FDE工程师学习资料'),op.topic('前沿部署工程师实战'))
        self.assertEqual(op.topic('2025年中国奶业年鉴'), '奶业年鉴')
        self.assertNotEqual(op.topic('农村统计年鉴'),op.topic('环境统计年鉴'))
        self.assertNotEqual(op.topic('区县指标面板数据'),op.topic('中国县域统计年鉴'))
        self.assertNotEqual(op.topic('小学数学教案'),op.topic('小学语文教案'))
        for name in ('三本套装PDF','电子资料','百度网盘秒发','微信12345678模板','高清合集'):
            self.assertFalse(op.topic(name))

    def test_independent_sellers_and_concentration(self):
        signal=lambda *rows:op.signal(rows,NOW,0)
        a = signal(history('a',40),history('a',60),history('a',30))
        b = signal(history('a',10),history('b',9),history('c',7))
        c = signal(history('a',86),history('b',1),history('c',0))
        self.assertEqual((a.sellers,a.rising,a.wants,a.verified),(1,1,60,0))
        self.assertGreater(b.score,max(a.score,c.score))
        self.assertTrue(b.verified)
        self.assertFalse(c.verified)
        crowded=signal(*(history(str(i),4) for i in range(50)))
        self.assertLess(crowded.score,b.score)

    def test_aligned_day_freshness_and_cold_start(self):
        one=history('a',10)
        for second in [history('b',9,lag=19*HOUR),history('b',9,lag=3*HOUR),
                       ('b',NOW,one[2][-1:]),('',NOW,one[2])]:
            self.assertEqual(op.signal([one,second],NOW,0).rising,1)
        cold=op.signal([('a',NOW,one[2][-1:])],NOW,0)
        self.assertEqual((cold.measured,cold.rising,cold.verified),(0,0,0))
        old=op.signal([history('a',10,10,age=20)],NOW,0)
        self.assertLess(old.score,op.signal([one],NOW,0).score)
        self.assertLess(old.score,op.signal([history('a',10,10,age=20)],NOW,.6).score)

    def test_current_page_reserves_exploration_without_padding(self):
        rows=[(str(n),op.Signal(score=88-n,verified=1),n) for n in range(13)]
        rows.extend([('a',op.Signal(new=True,score=3),1),('b',op.Signal(new=True,score=1),2)])
        order=op.arrange(rows)
        self.assertEqual((order[4],order[9]),('a','b'))
        self.assertEqual(set(order),{k for k,_,_ in rows})
        self.assertEqual(len(order),len(rows))

    def test_owner_scope_refunds_failed_states_and_unknown_payments(self):
        with sqlite3.connect(self.path) as main:
            main.executescript("""
            CREATE TABLE cookies(id,user_id);
            INSERT INTO cookies VALUES('7',1),('8',1),('9',2);
            CREATE TABLE item_info(cookie_id,item_id,item_title,created_at,deleted_at,platform_off_shelf);
            CREATE TABLE orders(cookie_id,item_id,amount,order_id,paid_at,deleted_at,order_status);
            CREATE TABLE seller_refunds(cookie_id,order_id,cents);
            INSERT INTO seller_refunds VALUES('7',2,100),('8',3,30),('9',1,100);
            """)
            for idx,(seller,state,at) in enumerate([('7','shipped',1),('7','completed',1),('8','paid',1),
                    ('9','completed',1),('7','cancelled',1),('8','completed',35),('7','paid',None)],1):
                key=str(120000+idx)
                main.execute("INSERT INTO item_info VALUES(?,?,?,datetime(?,'unixepoch'),NULL,0)",
                             (seller,key,'一人公司实战指南',NOW-12*DAY))
                main.execute("INSERT INTO orders VALUES(?,?,?,?,datetime(?,'unixepoch'),NULL,?)",
                             (seller,key,'1.00',idx,NOW-at*DAY if at else None,state))
        shop=op.shop(self.main,1,NOW)
        self.assertEqual(shop.paid,{'一人公司':2})
        self.assertEqual(shop.sellers,{'7','8'})
        self.assertEqual(len(shop.items),6)
        self.assertTrue(shop.owns(item(120001)))
        self.assertTrue(shop.owns(item(123456,seller_id='8')))
        self.assertFalse(shop.owns(item(120004,seller_id='9')))
        with service.db() as c:
            q=op.terms(c,1,NOW,{'奶业年鉴':op.Signal(rising=1,score=20)},shop)
            self.assertEqual(q[0],'奶业年鉴')
            self.assertIn(q[1],op.ADJACENT['一人公司'])
            op.record_queries(c,1,NOW,q)
            self.assertNotIn(q[1],op.terms(c,1,NOW,{},shop))
            self.assertEqual(op.terms(c,2,NOW,{},shop),q[1:])

    def test_budget_and_new_topic_source(self):
        cards=[dict(item_id=str(200000+n),title='数据模板',price='1',origin=source)
               for n,source in enumerate(['home','query','related','seller']*21)]
        ids,origins=explore.plan(cards,[r['item_id'] for r in cards],market.DEFAULT,
                                lead_count=3,query_count=2,peer_count=2)
        self.assertEqual(len(ids)+1+6+2+2,41)
        self.assertIn('主题拓展',origins.values())
        self.assertIn('首页采集',origins.values())

    def test_duplicate_observations_are_isolated_and_can_establish_demand(self):
        title='FDE工程师全套电子资料'
        with service.db() as c:
            shop=op.Shop({'13'})
            for at,n in [(NOW-DAY,10),(NOW,15)]:
                a=item(200001,title=title,seller_id='11',want_count=n)
                service.store_reading(c,1,a,at,'首页采集',market.DEFAULT)
                for seller in ('12','13'):
                    p=item(200000+int(seller),seller_id=seller,title=title,want_count=n)
                    op.observe_peer(c,1,p,at,shop)
            self.assertEqual(c.execute('SELECT count(*) FROM selection_peer').fetchone()[0],2)
            self.assertEqual(board.history(c,1,1)['total'],1)
            sig=op.market(c,1,market.DEFAULT,NOW,shop)['FDE工程师']
            self.assertEqual((sig.sellers,sig.rising,sig.wants),(2,2,10))
            self.assertFalse(op.market(c,2,market.DEFAULT,NOW,shop))
            self.assertEqual(op.controls(c,1,market.DEFAULT,NOW+DAY,[],shop),['200012'])
            c.execute("insert into selection_removed values(1,'200012','x','b',?)",(NOW,))
            self.assertFalse(op.controls(c,1,market.DEFAULT,NOW+DAY,[],shop))
            self.assertEqual(op.market(c,1,market.DEFAULT,NOW,shop)['FDE工程师'].sellers,1)
            op.controls(c,1,market.DEFAULT,NOW+16*DAY,[],shop)
            self.assertFalse(c.execute('select 1 from selection_peer').fetchone())

    def test_collection_applies_history_signal_without_reintroducing_old_items(self):
        title='FDE工程师学习资料包合集'
        with service.db() as c:
            for num in (100111,100112):
                for at,n in [(NOW-DAY,10),(NOW,18)]:
                    service.store_reading(c,1,item(num,title=title+str(num%10),want_count=n),
                                          at,'首页采集',market.DEFAULT)
        def read(uid,mode,**job):
            if mode=='recommendations':
                self.assertIn('FDE工程师',job['queries'])
                return 'act',[dict(item_id=str(n),title=t,price='1',origin='query')
                              for n,t in [(200001,'前沿部署工程师项目课件'),(200002,'天文启蒙课件'),
                                          (200003,title+'1'),(200004,'人像调色素材包')]],None
            values={200001:('前沿部署工程师项目课件',3),200002:('天文启蒙课件',9999),
                    200003:(title+'1',20),200004:('人像调色素材包',10)}
            return 'act',[item(int(k),title=values[int(k)][0],want_count=values[int(k)][1]) for k in job['ids']],None
        with patch.object(service,'read_batch',side_effect=read):
            self.assertEqual(service.collect_sample(1,market.DEFAULT,'act')[1],'done')
        with service.db() as c:
            b=board.board(c,1,market.DEFAULT)
            self.assertEqual([p['item_id'] for p in b['items']],['200001','200002','200004'])
            self.assertEqual(board.history(c,1,1)['total'],2)
            self.assertEqual(c.execute('select count(*) from selection_peer').fetchone()[0],1)
            self.assertFalse(board.board(c,2,market.DEFAULT)['items'])
            self.assertEqual(c.execute('select count(*) from products').fetchone()[0],5)

    def test_performance_uses_mature_recommendations_and_first_listing_only(self):
        with sqlite3.connect(self.path) as main:
            main.executescript("""
            CREATE TABLE cookies(id,user_id);
            CREATE TABLE item_publish_batches(id,user_id,total_count);
            CREATE TABLE item_publish_batch_rows(batch_id,cookie_id,item_id,status,updated_at);
            CREATE TABLE seller_refunds(cookie_id,order_id,cents);
            CREATE TABLE orders(cookie_id,item_id,order_id,order_status,paid_at,amount,deleted_at);
            INSERT INTO cookies VALUES('a',1),('b',1),('c',2);
            INSERT INTO seller_refunds VALUES('a',2,100);""")
            for i,acct in enumerate('aabc',1):
                main.execute('INSERT INTO item_publish_batches VALUES(?,1,1)',(str(i),))
                main.execute("""INSERT INTO item_publish_batch_rows VALUES(?,?,?,'success',datetime(?,'unixepoch'))""",
                             (str(i),acct,str(i),NOW-15*DAY+i))
                main.execute("""INSERT INTO orders VALUES(?,?,?,'shipped',datetime(?,'unixepoch'),'1',NULL)""",
                             (acct,str(i),i,NOW-15*DAY+i+i*HOUR))
        with service.db() as c:
            c.executemany("""INSERT INTO selection_trials(uid,item,target,batch,source) VALUES(1,?,?,?,'sample')""",
                          [('x','a','1'),('y','a','2'),('y','b','3'),('z','c','4')])
            empty=op.outcomes(c,1,self.main,NOW-16*DAY,['x','y','z','w'])
            self.assertIsNone(empty['seven_day_rate'])
            result=op.outcomes(c,1,self.main,NOW,['new'])
            self.assertEqual(result,dict(recommended=4,launched=2,sold=1,seven_day_rate=.5,
                                         sales_per_100=25,mean_first_hours=1))
            self.assertEqual(op.outcomes(c,2,self.main,NOW,[])['recommended'],0)
            self.assertEqual(op.outcomes(c,1,self.main,NOW+45*DAY,[])['recommended'],0)
