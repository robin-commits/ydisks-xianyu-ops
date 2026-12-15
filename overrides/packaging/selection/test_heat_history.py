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
    return dict(dict(item_id=str(n), title='模板 PDF',description='百度网盘发货',status='在线',price='2',price_kind='fixed',seller_id=str(n+1),
                     category='设计素材',want_count=10,collect_count=5,browse_count=90),**data)

class HeatHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(self.enter(service,'DATABASE',str(Path(directory.name)/'db')))
        account_plan = patch.object(service,'collection_account',return_value='current')
        account_plan.start()
        self.addCleanup(account_plan.stop)
        service.setup()
        self.now = int(time.time())

    def enter(self,obj,name,value):
        mock = patch.object(obj,name,value)
        mock.start()
        return mock.stop

    def test_review_missing_metric_does_not_overwrite_success_and_retries_incomplete_first(self):
        with service.db() as conn:
            for n in range(100000,100008):
                service.store_reading(conn,1,item(n),self.now-86400,'首页采集',service.DEFAULT)
            hist.set_enabled(conn,1,True,self.now-86400)
            conn.execute('INSERT INTO heat_reviewed SELECT 1,item,? FROM products',(self.now-90000,))
        def partial(uid,**opts):
            return 'current',[item(int(key),want_count=None,collect_count=None,browse_count=None)
                if key=='100000' else item(int(key),browse_count=None) if key=='100001'
                else item(int(key)) for key in opts['ids']],'暂停'
        with patch.object(service,'read_batch',side_effect=partial):
            self.assertEqual(service.review_heat(1,False)[1],'partial')
        with service.db() as conn:
            stats=hist.state(conn,1,self.now)
            self.assertEqual(stats['pending'],5)
            self.assertEqual(stats['progress']['100000']['recorded'],self.now-90000)
            self.assertEqual(stats['progress']['100001']['result'],'partial')
            self.assertEqual(stats['progress']['100007']['result'],'pending')
        service.setup()
        with patch.object(service,'read_batch',return_value=('current',[],None)) as read:
            service.review_heat(1,True)
            self.assertEqual(read.call_args.kwargs['ids'],['100005','100006','100007','100000','100001'])

    def test_short_window_is_displayed_after_full_observations(self):
        with service.db() as conn:
            for n,hours,wants in [(100001,2,90),(100002,24,20)]:
                service.store_reading(conn,1,item(n),self.now-hours*3600,'分享导入',service.DEFAULT,True)
                service.store_reading(conn,1,item(n,want_count=wants),self.now,'手动复查',service.DEFAULT)
            self.assertEqual(hist.state(conn,1,self.now)['history_ids']['1'],['100002','100001'])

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

    def test_new_import_compares_saved_readings_with_actual_eleven_hour_span(self):
        first=self.now-11*hist.HOUR
        with service.db() as conn:
            hist.observe(conn,1,item(want_count=237,collect_count=367,browse_count=2829),first,'import')
            self.assertEqual(hist.state(conn,1,self.now)['windows']['1'][0]['change'],{})
            hist.observe(conn,1,item(want_count=238,collect_count=367,browse_count=2850),self.now,'import')
            for days in ('1','3','7'):
                changes=hist.state(conn,1,self.now)['windows'][days][0]['change']
                self.assertEqual(changes['want_count'],{'delta':1,'from':first,'to':self.now})
                self.assertEqual(changes['collect_count']['delta'],0)
                self.assertEqual(changes['browse_count']['delta'],21)
                self.assertEqual(changes['want_count']['to']-changes['want_count']['from'],11*hist.HOUR)
            self.assertFalse(hist.state(conn,1,self.now+2*hist.DAY)['windows']['1'][0]['change'])

    def test_window_uses_nearest_metric_snapshot_near_target(self):
        with service.db() as conn:
            hist.observe(conn,1,item(want_count=10,collect_count=None),self.now-30*hist.HOUR,'import')
            hist.observe(conn,1,item(want_count=12,collect_count=8),self.now-24*hist.HOUR,'import')
            hist.observe(conn,1,item(want_count=13,collect_count=9,browse_count=None),self.now,'import')
            row=hist.state(conn,1,self.now)['windows']['1'][0]
            self.assertEqual(row['change']['want_count'],dict(delta=1,**{'from':self.now-24*hist.HOUR,'to':self.now}))
            self.assertEqual(row['change']['collect_count'],dict(delta=1,**{'from':self.now-24*hist.HOUR,'to':self.now}))
            self.assertNotIn('browse_count',row['change'])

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

    def test_legacy_import_and_archive_snapshots_recover_using_observation_time(self):
        baseline=self.now-hist.DAY
        with service.db() as conn:
            # 旧导入在详情中保有真实指标，但原版本没有写入热度采样表。
            service.upsert(conn,1,item(price='6.90',description='聊天交付',want_count=82,
                collect_count=32,browse_count=877,detail_checked_at=baseline),True)
            conn.execute("UPDATE products SET collected_at=? WHERE uid=1",(baseline-999,))
            service.store_reading(conn,1,item(100002,want_count=20),self.now,'首页采集',service.DEFAULT)
            archived=item(100002,want_count=10)
            conn.execute('UPDATE collection_history SET body=?,at=? WHERE uid=1 AND item=?',
                         (json.dumps(archived),baseline,'100002'))
            # 既有样本的真实值优先，缺失的字段可以从同秒保存快照补齐。
            conn.execute('INSERT INTO heat_samples VALUES(?,?,?,?,?,?,?)',(1,'100001',baseline,81,None,None,'detail'))
            conn.execute('PRAGMA user_version=12')
        service.setup()
        service.setup()
        with service.db() as conn:
            rows=conn.execute('SELECT want_count,collect_count,browse_count FROM heat_samples WHERE uid=1 AND item=? ORDER BY at',('100001',)).fetchall()
            self.assertEqual([tuple(row) for row in rows],[(81,32,877)])
            self.assertEqual(conn.execute('SELECT collected_at FROM products WHERE uid=1 AND item=?',('100001',)).fetchone()[0],baseline-999)
            service.store_reading(conn,1,item(want_count=86,collect_count=32,browse_count=900),self.now,'复查',service.DEFAULT,True)
            data=hist.state(conn,1,self.now)
            actual=next(row for row in data['windows']['1'] if row['item']=='100001')
            self.assertEqual({key:value['delta'] for key,value in actual['change'].items()},
                             dict(want_count=5,collect_count=0,browse_count=23))
            archived=next(row for row in data['windows']['1'] if row['item']=='100002')
            self.assertEqual(archived['change']['want_count']['delta'],10)
            self.assertFalse(hist.state(conn,2,self.now)['windows']['1'])

    def test_snapshot_recovery_rejects_unknown_reused_future_stale_and_wrong_item_times(self):
        details=[item(200001),item(200002,detail_checked_at=self.now,detail_reused=True),
                 item(200003,detail_checked_at=self.now+1),item(200004,detail_checked_at=self.now-31*hist.DAY),
                 item(200005,detail_checked_at=self.now,want_count=None,collect_count=None,browse_count=None),
                 item(200006,detail_checked_at=self.now,want_count=0,collect_count=0,browse_count=0)]
        with service.db() as conn:
            for detail in details:
                service.upsert(conn,1,detail,True)
            service.upsert(conn,1,item(200007,detail_checked_at=self.now),False)
            conn.execute("INSERT INTO products VALUES(1,'200008',?,1,?)",(json.dumps(item(200009,detail_checked_at=self.now)),self.now))
            hist.recover_saved_samples(conn,self.now)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT item,want_count,collect_count,browse_count FROM heat_samples')],
                             [('200006',0,0,0)])

    def test_schedules_and_observation_limits(self):
        now = dt.datetime(2026,12,10,9,6,tzinfo=service.SHANGHAI)
        rows=[item(100001+n,want_count=10+n,description="百度网盘发货") for n in range(24)]
        with service.db() as c:
            for product in rows:
                service.store_reading(c,1,product,int(now.timestamp())-3600,'首页采集',service.DEFAULT,current=True)
            hist.set_enabled(c,1,True,int(now.timestamp())-3600)
            before=hist.watched(c,1)
            self.assertEqual(before,[r['item_id'] for r in rows[4:]])
            hist.watch(c,1,'100001',True)
            self.assertNotIn(before[0],hist.watched(c,1))
            self.assertIn('100001',hist.watched(c,1))
            self.assertEqual(len(hist.watched(c,1)),20)
            service.schedule(c,now)
            service.schedule(c,now)
            self.assertEqual(c.execute("SELECT count(*) FROM jobs WHERE kind='review_heat'").fetchone()[0],1)
            self.assertEqual(hist.due(c,now.replace(hour=21)),[])
            c.execute("UPDATE jobs SET state='done' WHERE kind='review_heat'")
            self.assertEqual(hist.due(c,now.replace(hour=18)),[(1,'heat 2026-12-10 18:00')])
            self.assertEqual(hist.due(c,now.replace(hour=21)),[])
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
            self.assertEqual(c.execute('SELECT count(*) FROM heat_samples').fetchone()[0],25)

    def test_pause_queued_review_is_idempotent_and_preserves_schedule(self):
        with service.db() as conn:
            hist.set_enabled(conn,1,True,self.now)
            service.enqueue(conn,1,'review_heat',{},'review-slot')
        for _ in range(2):
            with service.db() as conn:
                self.assertEqual(service.action(conn,1,{'action':'heat_pause'}),{'ok':True})
        with service.db() as conn:
            review=hist.state(conn,1,self.now)['review']
            self.assertEqual(review['state'],'done')
            self.assertEqual(review['message'],'已暂停复查')
            self.assertTrue(review['pause_requested'])
            self.assertTrue(hist.state(conn,1,self.now)['enabled'])
            self.assertIsNone(service.claim_job(conn))
        # 空闲时调用同一接口也不会建立任务或改变未来排期。
        with service.db() as conn:
            service.action(conn,1,{'action':'heat_pause'})
            self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],1)

    def test_pause_running_review_is_scoped_to_owner_and_task_kind(self):
        with service.db() as conn:
            service.enqueue(conn,1,'review_heat',{})
            service.enqueue(conn,1,'sample',{},'sample-slot')
            service.enqueue(conn,1,'import',{'text':'fixture'})
            service.enqueue(conn,2,'review_heat',{})
            conn.execute("UPDATE jobs SET state='running' WHERE uid=1 AND kind='review_heat'")
        with service.db() as conn:
            service.action(conn,1,{'action':'heat_pause'})
        with service.db() as conn:
            rows=conn.execute('SELECT id,uid,kind,args,state FROM jobs ORDER BY id').fetchall()
            self.assertTrue(json.loads(rows[0]['args'])['pause_requested'])
            self.assertEqual(rows[0]['state'],'running')
            self.assertEqual([json.loads(row['args']).get('pause_requested') for row in rows[1:]],[None,None,None])
            self.assertEqual([row['state'] for row in rows[1:]],['queued','queued','queued'])
        self.assertFalse(service.review_pause_requested(2,rows[0]['id']))
        self.assertFalse(service.review_pause_requested(1,None))
        self.assertFalse(service.review_pause_requested(1,999999))

    def test_pause_before_first_batch_never_reads_platform(self):
        for uid,scheduled in enumerate((False,True),1):
            with self.subTest(scheduled=scheduled):
                with service.db() as conn:
                    service.store_reading(conn,uid,item(),self.now,'首页采集',service.DEFAULT)
                    hist.set_enabled(conn,uid,True,self.now)
                    service.enqueue(conn,uid,'review_heat',{},'review-slot' if scheduled else None)
                    conn.execute("UPDATE jobs SET state='running' WHERE uid=?",(uid,))
                    job=dict(conn.execute('SELECT * FROM jobs WHERE uid=?',(uid,)).fetchone())
                with service.db() as conn:
                    service.action(conn,uid,{'action':'heat_pause'})
                with patch.object(service,'read_batch') as read:
                    message,status=service.run_job(job)
                    self.assertEqual(status,'done')
                    self.assertIn('已暂停复查',message)
                    read.assert_not_called()

    def test_pause_during_batch_saves_results_and_allows_a_fresh_task(self):
        for uid,scheduled in enumerate((False,True),1):
            with self.subTest(scheduled=scheduled):
                with service.db() as conn:
                    for n in range(7):
                        service.store_reading(conn,uid,item(910000+n),self.now-60,'首页采集',service.DEFAULT)
                    hist.set_enabled(conn,uid,True,self.now-60)
                    service.enqueue(conn,uid,'review_heat',{},'review-slot' if scheduled else None)
                    conn.execute("UPDATE jobs SET state='running' WHERE uid=?",(uid,))
                    job=dict(conn.execute('SELECT * FROM jobs WHERE uid=?',(uid,)).fetchone())
                def read(owner,**kw):
                    # 模拟页面在当前批次尚未返回时点击暂停。
                    with service.db() as conn:
                        service.action(conn,owner,{'action':'heat_pause'})
                    return 'current',[item(int(key),want_count=20) for key in kw['ids']],None
                with patch.object(service,'read_batch',side_effect=read) as reader,patch.object(service.time,'sleep') as sleep:
                    message,status=service.run_job(job)
                    self.assertEqual((status,reader.call_count),('done',1))
                    self.assertIn('已记录 5/7 件商品 · 已暂停复查',message)
                    sleep.assert_not_called()
                with service.db() as conn:
                    self.assertEqual(conn.execute('SELECT count(*) FROM heat_reviewed WHERE uid=?',(uid,)).fetchone()[0],5)
                    self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples WHERE uid=? AND want_count=20',(uid,)).fetchone()[0],5)
                    conn.execute('UPDATE jobs SET state=?,message=? WHERE id=?',(status,message,job['id']))
                    self.assertTrue(hist.state(conn,uid,self.now)['enabled'])
                    service.enqueue(conn,uid,'review_heat',{})
                    fresh=dict(service.claim_job(conn))
                    self.assertNotIn('pause_requested',json.loads(fresh['args']))
                with patch.object(service,'read_batch',side_effect=lambda owner,**kw:
                    ('current',[item(int(key),want_count=21) for key in kw['ids']],None)) as reader,patch.object(service.time,'sleep'):
                    self.assertEqual(service.run_job(fresh)[1],'done')
                    self.assertEqual(reader.call_count,2)
                with service.db() as conn:
                    conn.execute("UPDATE jobs SET state='done' WHERE id=?",(fresh['id'],))

    def test_pause_between_batches_stops_the_next_read(self):
        with service.db() as conn:
            for n in range(6):
                service.store_reading(conn,1,item(920000+n),self.now-60,'首页采集',service.DEFAULT)
            service.enqueue(conn,1,'review_heat',{})
            job=dict(service.claim_job(conn))
        def pause(_):
            with service.db() as conn:
                service.action(conn,1,{'action':'heat_pause'})
        with patch.object(service,'read_batch',side_effect=lambda owner,**kw:
            ('current',[item(int(key)) for key in kw['ids']],None)) as reader,patch.object(service.time,'sleep',side_effect=pause):
            message,status=service.run_job(job)
            self.assertEqual((status,reader.call_count),('done',1))
            self.assertIn('已暂停复查',message)

    def test_scheduled_review_covers_all_due_history_and_imports_in_small_batches(self):
        with service.db() as c:
            for n in range(60):
                service.store_reading(c,1,item(100000+n),self.now,'首页采集',service.strategy({}))
            hist.watch(c,1,'100059',True)
            service.store_reading(c,1,item(200000),self.now,'分享导入',service.strategy({}),True)
            service.upsert(c,1,item(200001),True)
            hist.set_enabled(c,1,True,int(dt.datetime(2026,12,10,8,tzinfo=service.SHANGHAI).timestamp()))
            for hour in hist.TIMES:
                now=dt.datetime(2026,12,10,hour,6,tzinfo=service.SHANGHAI)
                self.assertEqual(len(hist.due(c,now)),1)
        calls=[]
        def read(uid,**kw):
            calls.append(kw)
            return 'current',[item(int(key),want_count=20) for key in kw['ids']],None
        with patch.object(service,'read_batch',side_effect=read),patch.object(service.time,'sleep'):
            self.assertEqual(service.review_heat(1,True)[1],'done')
            first=[key for call in calls for key in call['ids']]
            self.assertEqual(len(first),62)
            self.assertEqual(set(first[:3]),{'100059','200000','200001'})
            self.assertTrue(all(call['spaced'] for call in calls))
            self.assertTrue(all(len(call['ids'])<=service.REVIEW_BATCH_SIZE for call in calls))
            self.assertEqual(set(first),{str(100000+n) for n in range(60)}|{'200000','200001'})
            calls.clear()
            self.assertEqual(service.review_heat(1,True)[1],'done')
            self.assertEqual(calls,[])
            with patch.object(service.time,'time',return_value=self.now+service.REVIEW_INTERVAL+60):
                self.assertEqual(service.review_heat(1,True)[1],'done')
            self.assertCountEqual([key for call in calls for key in call['ids']],first)

    def test_manual_review_covers_all_items_and_updates_progress_between_batches(self):
        with service.db() as conn:
            for n in range(37):
                service.store_reading(conn,1,item(820000+n),self.now-60,'首页采集',service.DEFAULT)
            service.store_reading(conn,1,item(820000),self.now-60,'分享导入',service.DEFAULT,True)
            # 旧归档可能缺少商品缓存，复查仍须读取并保留已有入库时间。
            conn.execute("UPDATE collection_history SET first_seen=? WHERE uid=1 AND item='820001'",(self.now-3600,))
            conn.execute("DELETE FROM products WHERE uid=1 AND item='820001'")
            service.store_reading(conn,1,item(830000,price='99'),self.now-60,'分享导入',service.DEFAULT,True)
            service.store_reading(conn,2,item(840000),self.now-60,'首页采集',service.DEFAULT)
            service.enqueue(conn,1,'review_heat',{'account':'current'})
            job=dict(service.claim_job(conn))
        seen=[]
        progress=[]
        def read(uid,**kwargs):
            self.assertEqual(uid,1)
            self.assertTrue(kwargs['spaced'])
            self.assertEqual(kwargs['expected_account'],'current')
            self.assertLessEqual(len(kwargs['ids']),service.REVIEW_BATCH_SIZE)
            with service.db() as conn:
                progress.append(conn.execute('SELECT message FROM jobs WHERE id=?',(job['id'],)).fetchone()[0])
            seen.extend(kwargs['ids'])
            rows=[item(int(key),want_count=21) for key in kwargs['ids']]
            return 'current',rows+[rows[0]],None
        with patch.object(service,'read_batch',side_effect=read),patch.object(service.time,'sleep') as sleep:
            message,status=service.run_job(job)
        self.assertEqual(status,'done')
        self.assertIn('已记录 38/38 件商品',message)
        self.assertEqual(len(seen),38)
        self.assertEqual(len(set(seen)),38)
        self.assertNotIn('840000',seen)
        self.assertIn('已记录 0/38 件商品',progress[0])
        self.assertIn('已记录 35/38 件商品',progress[-1])
        self.assertEqual(sleep.call_count,7)
        self.assertTrue(all(call.args==(3,) for call in sleep.call_args_list))
        with service.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_reviewed WHERE uid=1').fetchone()[0],38)
            self.assertEqual(conn.execute("SELECT collected_at FROM products WHERE uid=1 AND item='820001'").fetchone()[0],self.now-3600)
            self.assertTrue(all(json.loads(row[0])['want_count']==21
                for row in conn.execute('SELECT body FROM products WHERE uid=1')))

    def test_missing_details_do_not_stop_later_review_batches(self):
        with service.db() as conn:
            for n in range(21):
                service.store_reading(conn,1,item(850000+n),self.now-60,'首页采集',service.DEFAULT)
        seen=[]
        def read(uid,**kwargs):
            seen.extend(kwargs['ids'])
            return 'current',[item(int(key),want_count=22) for key in kwargs['ids'] if key!='850001'],None
        with patch.object(service,'read_batch',side_effect=read),patch.object(service.time,'sleep'):
            message,status=service.review_heat(1,False)
        self.assertEqual((status,len(seen)),('partial',21))
        self.assertIn('已记录 20/21 件商品',message)
        self.assertIn('1 件未返回商品详情',message)
        with service.db() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM heat_reviewed WHERE uid=1 AND item='850001'").fetchone())

    def test_scheduled_review_retries_items_missing_from_platform_response(self):
        with service.db() as c:
            for n in range(6):
                service.store_reading(c,1,item(810000+n),self.now-60,'首页采集',service.DEFAULT)
            hist.set_enabled(c,1,True,self.now-60)

        review_calls=0
        def omit_four(uid,**kwargs):
            nonlocal review_calls
            review_calls+=1
            rows=[item(int(kwargs['ids'][0]),want_count=21)] if review_calls==1 else []
            return 'current',rows,None

        with patch.object(service,'read_batch',side_effect=omit_four),patch.object(service.time,'sleep'):
            message,status=service.review_heat(1,True)
        self.assertEqual(status,'partial')
        self.assertIn('已记录 1/6 件商品',message)
        with service.db() as c:
            marked={row[0] for row in c.execute('SELECT item FROM heat_reviewed WHERE uid=1')}
        self.assertEqual(marked,{'810000'})

        calls=[]
        def all_rows(uid,**kwargs):
            calls.extend(kwargs['ids'])
            return 'current',[item(int(key),want_count=22) for key in kwargs['ids']],None

        with patch.object(service,'read_batch',side_effect=all_rows),patch.object(service.time,'sleep'):
            service.review_heat(1,True)
        self.assertIn('810001',calls)
        self.assertIn('810004',calls)

    def test_saved_prices_never_gate_manual_or_scheduled_review(self):
        archived=item(730001)
        imported=item(730002,price='99',description='聊天交付')
        with service.db() as c:
            service.store_reading(c,1,archived,self.now-86400,'首页采集',service.DEFAULT)
            service.store_reading(c,1,imported,self.now-86400,'分享导入',service.DEFAULT,True)
            hist.watch(c,1,imported['item_id'],False)
            hist.set_enabled(c,1,True,self.now-86400)
        for scheduled in (True,False):
            rows=[dict(archived,price='88',want_count=90),imported]
            with patch.object(service,'read_batch',return_value=('current',rows,None)) as read:
                self.assertEqual(service.review_heat(1,scheduled)[1],'done')
                self.assertCountEqual(read.call_args.kwargs['ids'],['730001','730002'])
        with service.db() as c:
            data=hist.state(c,1,self.now,'0.50','5')
            self.assertEqual(data['review_count'],2)
            self.assertCountEqual(data['history_ids']['1'],['730001','730002'])
            row=next(r for r in data['windows']['1'] if r['item']=='730001')
            self.assertEqual((row['price'],row['change']['want_count']['delta']),('88',80))
            c.execute('DELETE FROM collection_history WHERE uid=1')
            self.assertTrue(hist.due(c,dt.datetime.now(service.SHANGHAI).replace(hour=9,minute=0)))

    def test_review_stops_on_platform_restriction(self):
        with service.db() as c:
            for n in range(8):
                service.store_reading(c,1,item(100000+n),self.now,'首页采集',service.strategy({}))
        with patch.object(service,'read_batch',return_value=('current',[],'闲鱼限制读取')) as read:
            self.assertEqual(service.review_heat(1,False)[1],'blocked')
            self.assertEqual(read.call_count,1)


    def test_import_watch_limit_eviction_and_persistent_exclusions(self):
        with service.db() as c:
            for n in range(21):
                service.upsert(c,1,item(300000+n,want_count=n),True)
            self.assertEqual(len(hist.watched(c,1)),20)
            self.assertNotIn('300000',hist.watched(c,1))
            service.upsert(c,1,item(300000,want_count=99999),True)
            self.assertNotIn('300000',hist.watched(c,1))
            hist.watch(c,1,'300001',False)
            service.upsert(c,1,item(300001),True)
            self.assertNotIn('300001',hist.watched(c,1))
            self.assertEqual(len(hist.watched(c,1)),19)
        service.setup()
        with service.db() as c:
            self.assertNotIn('300001',hist.watched(c,1))
            self.assertNotIn('300000',hist.watched(c,1))
            hist.watch(c,1,'300001',True)
            self.assertIn('300001',hist.watched(c,1))
            self.assertEqual(len(hist.watched(c,1)),20)
            service.upsert(c,2,item(300000),True)
            self.assertEqual(hist.watched(c,2),['300000'])
            service.upsert(c,1,item(300002),True)
            self.assertEqual(len(hist.watched(c,1)),20)

    def test_import_backfill_runs_once_and_accepts_missing_metrics(self):
        with service.db() as c:
            service.upsert(c,1,item(want_count=None,collect_count=None,browse_count=None),True)
            self.assertEqual(hist.watched(c,1),['100001'])
            c.execute('UPDATE heat_entities SET watched=0')
            c.execute('PRAGMA user_version=7')
        service.setup()
        with service.db() as c:
            self.assertEqual(hist.watched(c,1),['100001'])
            hist.watch(c,1,'100001',False)
        service.setup()
        with service.db() as c:
            self.assertFalse(hist.watched(c,1))
            service.upsert(c,1,item(),True)
            self.assertFalse(hist.watched(c,1))
            c.execute('DELETE FROM products')
            c.execute('DELETE FROM heat_entities')
            service.upsert(c,1,item(),True)
            self.assertFalse(hist.watched(c,1))

    def test_eviction_keeps_real_seven_day_growth_before_cumulative_heat(self):
        with service.db() as c:
            for n in range(20):
                product=item(400000+n,want_count=1000+n if n else 5)
                service.upsert(c,1,product,True)
                hist.observe(c,1,item(400000+n,want_count=1000+n if n else 0),self.now-7*hist.DAY,'detail')
                hist.observe(c,1,product,self.now,'detail')
            service.upsert(c,1,item(500000,want_count=1),True)
            self.assertIn('400000',hist.watched(c,1))
            self.assertNotIn('400001',hist.watched(c,1))
            self.assertIn('500000',hist.watched(c,1))

    def test_all_history_participates_without_fifty_row_truncation(self):
        with service.db() as c:
            for n in range(70):
                baseline=item(600000+n,want_count=10)
                hist.observe(c,1,baseline,self.now-hist.DAY,'detail')
                service.store_reading(c,1,item(600000+n,want_count=11+n),self.now,'首页采集',service.strategy({}))
            board=hist.state(c,1,self.now)
            self.assertEqual(len(board['rising_windows']['1']),70)
            self.assertEqual(board['window_counts']['1'],dict(total=70,comparable=70,rising=70))
            for days in ('3','7'):
                self.assertEqual(len(board['rising_windows'][days]),70)
                self.assertEqual(board['window_counts'][days],dict(total=70,comparable=70,rising=70))
                self.assertEqual(len(board['history_ids'][days]),70)
            hist.watch(c,1,'600001',True)
            self.assertEqual(len(hist.state(c,1,self.now)['rising_windows']['1']),70)
            self.assertEqual(len(hist.state(c,1,self.now+2*hist.DAY)['windows']['1']),70)

    def test_history_includes_positive_flat_negative_and_uncompared(self):
        with service.db() as c:
            for number,wants in enumerate([12,10,6,4],100001):
                if number!=100004:
                    hist.observe(c,1,item(number),self.now-hist.DAY,'detail')
                service.store_reading(c,1,item(number,want_count=wants),self.now,'首页采集',service.DEFAULT)
            service.store_reading(c,1,item(100007,want_count=None,browse_count=None,collect_count=None),self.now,'首页采集',service.DEFAULT)
            hist.observe(c,2,item(100005),self.now,'detail')
            service.store_reading(c,1,item(100006,price='99'),self.now,'分享导入',service.DEFAULT,True)
            data=hist.state(c,1,self.now)
            self.assertEqual(data['history_ids']['1'][:3],['100001','100002','100003'])
            self.assertEqual(set(data['history_ids']['1'][3:]),{'100004','100006','100007'})
            self.assertEqual(data['window_counts']['1'],dict(total=6,comparable=3,rising=1))
            self.assertEqual(data['window_counts']['7'],dict(total=6,comparable=3,rising=1))
            self.assertEqual(len(data['history_ids']['7']),6)

    def test_incomplete_import_review_updates_without_ranking_or_rewatching(self):
        with service.db() as c:
            incomplete=item(description='聊天交付',price='99',want_count=None,collect_count=0)
            service.store_reading(c,1,incomplete,self.now-86400,'分享导入',service.DEFAULT,True)
            hist.watch(c,1,'100001',False)
            self.assertEqual(hist.state(c,1,self.now)['review_count'],1)
        with patch.object(service,'read_batch',return_value=('current',[dict(incomplete,want_count=2)],None)):
            self.assertEqual(service.review_heat(1,False)[1],'done')
        with service.db() as c:
            row=service.state(c,1)['imports'][0]
            self.assertGreaterEqual(row['detail_checked_at'],self.now)
            self.assertEqual((row['want_count'],row['collect_count']),(2,0))
            self.assertEqual(c.execute('SELECT count(*) FROM heat_samples').fetchone()[0],2)
            self.assertFalse(hist.watched(c,1))
            self.assertEqual(hist.state(c,1,self.now)['history_ids']['1'],['100001'])
            self.assertFalse(hist.state(c,1,self.now)['rising_windows']['1'])

    def test_comparison_windows_do_not_fall_back_to_recent_snapshots(self):
        older=self.now-3*86400-14*3600
        recent=self.now-90*60
        snapshots=[{'at':older,'want_count':10,'collect_count':20,'browse_count':30},
                   {'at':recent,'want_count':12,'collect_count':22,'browse_count':32}]
        changes=hist.values(snapshots,3,self.now)
        self.assertNotIn('want_count',changes)

        baseline=recent-3*hist.DAY-hist.HOUR
        snapshots[0]['at']=baseline
        changes=hist.values(snapshots,3,self.now)
        self.assertEqual(changes['want_count']['delta'],2)
        self.assertEqual(changes['want_count']['from'],baseline)
        self.assertEqual(changes['want_count']['to'],recent)

    def test_removed_import_stays_in_trends_in_all_windows(self):
        with service.db() as c:
            imported=item(710001,price='6.90',description='聊天交付',want_count=82,collect_count=32,browse_count=877)
            duplicate=item(710002)
            service.store_reading(c,1,imported,self.now,'分享导入',service.DEFAULT,True)
            service.store_reading(c,1,duplicate,self.now,'首页采集',service.DEFAULT)
            service.store_reading(c,1,duplicate,self.now,'分享导入',service.DEFAULT,True)
            service.store_reading(c,2,item(710003,price='8'),self.now,'分享导入',service.DEFAULT,True)
            hist.watch(c,1,imported['item_id'],False)
            data=hist.state(c,1,self.now)
            self.assertNotIn('710001',data['watched'])
            for days in ('1','3','7'):
                self.assertCountEqual(data['history_ids'][days],['710001','710002'])
                self.assertEqual(data['window_counts'][days],dict(total=2,comparable=0,rising=0))
            self.assertIsNone(c.execute("SELECT 1 FROM collection_history WHERE uid=1 AND item='710001'").fetchone())
            # 旧导入没有采样行或观测实体，仍展示真实保存的累计值，净增保持未知。
            c.execute("DELETE FROM heat_samples WHERE uid=1 AND item='710001'")
            c.execute("DELETE FROM heat_entities WHERE uid=1 AND item='710001'")
            data=hist.state(c,1,self.now)
            row=next(r for r in data['windows']['1'] if r['item']=='710001')
            self.assertIn('710001',data['history_ids']['1'])
            self.assertEqual(row['counts'],dict(want_count=82,collect_count=32,browse_count=877))
            self.assertEqual((row['at'],row['change']),(self.now,{}))
            service.action(c,1,dict(action='delete_import',item='710001'))
            service.action(c,1,dict(action='delete_import',item='710002'))
            self.assertEqual(hist.state(c,1,self.now)['history_ids']['1'],['710002'])

    def test_verification_pause_expires_automatically_without_replaying_jobs(self):
        now=dt.datetime.now(service.SHANGHAI).replace(hour=9,minute=0)
        with service.db() as c:
            service.store_reading(c,1,item(),self.now,'分享导入',service.DEFAULT,True)
            hist.set_enabled(c,1,True,int(now.timestamp())-3600)
            c.execute("INSERT INTO jobs(uid,kind,args,state,created) VALUES(1,'sample','{}','blocked',?)",(self.now,))
        service.stop_message(1,'VERIFY_REQUIRED','商品复查')
        with service.db() as c:
            self.assertTrue(service.verification_hold(c,1))
            self.assertFalse(service.verification_hold(c,2))
            for action in ('sample','heat_review','import'):
                with self.assertRaises(ValueError):service.action(c,1,{'action':action})
        with patch.object(service,'read_platform') as read:
            self.assertEqual(service.review_heat(1,False)[1],'blocked')
            self.assertEqual(service.read_batch(1,mode='recommendations')[1],[])
            read.assert_not_called()
        with service.db() as c:
            c.execute('INSERT OR REPLACE INTO sample_holds VALUES(?,?)',(1,'读取中止 · '+service.STOP_REASONS['VERIFY_REQUIRED']))
            c.execute('INSERT OR REPLACE INTO sample_holds VALUES(?,?)',(2,'其他原因'))
            c.execute('UPDATE selection_pause SET until=1 WHERE uid=1')
            self.assertIsNone(service.pause_info(c,1))
            self.assertFalse(service.verification_hold(c,1))
            self.assertFalse(c.execute('SELECT 1 FROM sample_holds WHERE uid=1').fetchone())
            self.assertTrue(c.execute('SELECT 1 FROM sample_holds WHERE uid=2').fetchone())
            self.assertEqual(c.execute('SELECT state FROM jobs').fetchone()[0],'blocked')
            self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
            service.schedule(c,now)
            self.assertTrue(c.execute("SELECT 1 FROM jobs WHERE kind='review_heat'").fetchone())
            self.assertEqual(c.execute("SELECT count(*) FROM jobs WHERE kind='sample'").fetchone()[0],1)

    def test_legacy_verification_hold_and_rate_limit_expire_for_only_the_owner(self):
        with service.db() as c:
            c.execute('INSERT INTO sample_holds VALUES(?,?)',(1,service.STOP_REASONS['VERIFY_REQUIRED']))
            self.assertFalse(service.verification_hold(c,1))
            c.execute('INSERT INTO selection_pause VALUES(?,?,?)',(1,service.STOP_REASONS['RATE_LIMITED'],1))
            c.execute('INSERT INTO sample_holds VALUES(?,?)',(1,service.STOP_REASONS['RATE_LIMITED']))
            self.assertIsNone(service.pause_info(c,1))
            self.assertFalse(c.execute('SELECT 1 FROM sample_holds WHERE uid=1').fetchone())

    def test_concurrent_imports_keep_atomic_twenty_item_limit(self):
        from concurrent.futures import ThreadPoolExecutor
        def save(n):
            with service.db() as c:
                service.upsert(c,1,item(700000+n,want_count=n),True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(save,range(25)))
        with service.db() as c:
            self.assertEqual(len(hist.watched(c,1)),20)
            self.assertEqual(c.execute('SELECT count(*) FROM heat_watch_exclusions').fetchone()[0],5)

    def test_active_scheduled_job_survives_recent_job_limit(self):
        with service.db() as c:
            c.execute("INSERT INTO jobs(uid,kind,args,slot,state,created) VALUES(1,'review_heat','{}','old-review','running',?)",(self.now,))
            active=c.execute('SELECT last_insert_rowid()').fetchone()[0]
            for i in range(7):
                c.execute("INSERT INTO jobs(uid,kind,args,slot,state,created) VALUES(1,'sample','{}',?,'done',?)",('done-'+str(i),self.now))
            c.execute("INSERT INTO jobs(uid,kind,args,slot,state,created) VALUES(1,'sample','{}','next-sample','queued',?)",(self.now,))
            current=service.state(c,1)
            self.assertIsNone(current['active_manual'])
            self.assertEqual((current['active_job']['id'],current['active_job']['kind']),(active,'review_heat'))
            self.assertNotIn(active,[job['id'] for job in current['jobs']])
            self.assertIsNone(service.state(c,2)['active_job'])

    def test_import_without_cloud_evidence_is_watched_but_cannot_rank(self):
        product=item(description='卖家通过聊天交付资源',want_count=None,collect_count=None,browse_count=None)
        with service.db() as c:
            service.upsert(c,1,product,True)
            self.assertEqual(hist.watched(c,1),['100001'])
            hist.watch(c,1,'100001',False)
            service.upsert(c,1,product,True)
            self.assertFalse(hist.watched(c,1))
            hist.watch(c,1,'100001',True)
            self.assertFalse(hist.state(c,1,self.now)['rising_windows']['1'])
            c.execute('DELETE FROM heat_entities')
            c.execute('PRAGMA user_version=8')
        service.setup()
        with service.db() as c:
            self.assertEqual(hist.watched(c,1),['100001'])
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],14)

    def test_growth_presentation_uses_only_owned_cached_metadata(self):
        now=self.now
        with service.db() as conn:
            service.store_reading(conn,1,item(images=['/owned.png'],url='/owned',seller_url='/seller'),now,'首页采集',service.DEFAULT)
            service.upsert(conn,2,item(images=['/other.png'],url='/other'),False)
            row=hist.state(conn,1,now)['windows']['1'][0]
            self.assertEqual((row['images'],row['url'],row['seller_url'],row['price']),(['/owned.png'],'/owned','/seller','2'))
            self.assertIn('网盘',row['file_evidence'])
            self.assertEqual((row['counts']['want_count'],row['at']),(10,now))

if __name__=='__main__':
    unittest.main()
