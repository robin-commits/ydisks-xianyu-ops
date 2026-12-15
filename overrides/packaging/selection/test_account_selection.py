"""多账号只决定读取会话，商品与热度历史按用户和商品统一存储。"""
import json
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import market
import sample_board
import service
from test_sample_board import item


class AccountSelectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(service, 'DATABASE', str(Path(folder.name) / 'selection.db'))
        database.start()
        self.addCleanup(database.stop)
        service.setup()

    def test_default_rotation_custom_order_wrap_and_restart(self):
        with patch.object(service, 'read_platform', return_value=('b', ['b', 'a', 'c'])) as read:
            self.assertEqual([service.collection_account(1) for _ in range(4)], ['b', 'a', 'c', 'b'])
            service.setup()
            self.assertEqual(service.collection_account(1), 'a')
            self.assertEqual(service.collection_account(2), 'b')
            read.assert_called_with(2, mode='account_plan', requested_account='')

    def test_fixed_mode_and_reset_to_new_start(self):
        with service.db() as conn:
            service.action(conn, 1, {'action': 'account_rotation', 'rotation': False})
        with patch.object(service, 'read_platform', return_value=('b', ['b', 'a'])):
            self.assertEqual([service.collection_account(1, 'b') for _ in range(3)], ['b'] * 3)
        with service.db() as conn:
            service.action(conn, 1, {'action': 'account_rotation', 'rotation': True})
        with patch.object(service, 'read_platform', return_value=('b', ['b', 'a'])):
            self.assertEqual(service.collection_account(1), 'b')
        with patch.object(service, 'read_platform', return_value=('a', ['b', 'a'])):
            self.assertEqual(service.collection_account(1, 'a'), 'a')

    def test_reorder_and_deleted_cursor_follow_current_order(self):
        with patch.object(service, 'read_platform', return_value=('a', ['a', 'b', 'c'])):
            self.assertEqual(service.collection_account(1), 'a')
        with patch.object(service, 'read_platform', return_value=('a', ['b', 'a', 'c'])):
            self.assertEqual(service.collection_account(1), 'c')
        with patch.object(service, 'read_platform', return_value=('a', ['b', 'a'])):
            self.assertEqual(service.collection_account(1), 'a')

    def test_invalid_plan_or_foreign_account_stops_without_fallback(self):
        for plan in [('a', []), ('x', ['a']), ('a', ['a', None])]:
            with self.subTest(plan=plan), patch.object(service, 'read_platform', return_value=plan):
                with self.assertRaises(ValueError):
                    service.collection_account(1)
        with patch.object(service, 'read_platform', side_effect=ValueError('ACCOUNT_UNAVAILABLE')) as read:
            with self.assertRaisesRegex(ValueError, 'ACCOUNT_UNAVAILABLE'):
                service.collection_account(1, 'foreign')
            self.assertEqual(read.call_count, 1)
        with service.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM selection_accounts').fetchone()[0], 0)

    def test_action_validation_and_job_captures_manual_account(self):
        for invalid in ['', [], 123, ' ']:
            with self.subTest(invalid=invalid), service.db() as conn:
                with self.assertRaises(ValueError):
                    service.action(conn, 1, {'action': 'sample', 'account': invalid})
        with service.db() as conn:
            with self.assertRaises(ValueError):
                service.action(conn, 1, {'action': 'account_rotation', 'rotation': 'true'})
            service.action(conn, 1, {'action': 'sample', 'account': 'b'})
            args = json.loads(conn.execute('SELECT args FROM jobs').fetchone()[0])
            self.assertEqual(args['account'], 'b')
            self.assertNotIn('account', json.loads(conn.execute('SELECT options FROM sample_preferences').fetchone()[0]))

    def test_manual_and_scheduled_sample_use_one_pinned_account(self):
        for requested in ['b', None]:
            with self.subTest(requested=requested), patch.object(service, 'paused_message', return_value=None), \
                    patch.object(service, 'collection_account', return_value='c') as plan, \
                    patch.object(service, 'collect_sample', return_value=('finished', 'done')) as collect:
                result = service.run_job({'id': 1, 'uid': 1, 'kind': 'sample', 'slot': 'schedule' if requested is None else None,
                                          'args': json.dumps({'account': requested})})
                plan.assert_called_once_with(1, requested)
                collect.assert_called_once_with(1, market.strategy({}), 'c')
                self.assertEqual(result, ('finished · 采集账号 c', 'done'))

    def test_platform_pause_prevents_rotation_and_browser(self):
        with patch.object(service, 'paused_message', return_value='暂停中'), \
                patch.object(service, 'collection_account') as plan, patch.object(service, 'collect_sample') as collect:
            self.assertEqual(service.run_job({'id': 1, 'uid': 1, 'kind': 'sample', 'args': '{}'}), ('暂停中', 'blocked'))
            plan.assert_not_called()
            collect.assert_not_called()

    def test_cross_account_homepages_merge_one_history_and_metric_series(self):
        cards = [dict(item_id='100001', title='PDF 网盘', price='1')]
        for account, at, wants in [('a', 1700000000, 10), ('b', 1700003600, 15)]:
            with patch.object(service.time, 'time', return_value=at), patch.object(service.time, 'sleep'), \
                    patch.object(service, 'read_batch', side_effect=[(account, cards, None), (account, [item('100001', want_count=wants)], None)]) as read:
                service.collect_sample(1, market.DEFAULT, account)
                if account=='b':
                    self.assertEqual(read.call_count,1)
                    service.review_heat(1,False,account=account)
                self.assertTrue(all(call.kwargs['expected_account'] == account for call in read.call_args_list))
        with service.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM products WHERE uid=1').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT count(*) FROM collection_history WHERE uid=1').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples WHERE uid=1').fetchone()[0], 2)
            history = sample_board.history(conn, 1, 1)['items']
            self.assertEqual((len(history), history[0]['want_count']), (1, 15))
            self.assertEqual(sample_board.history(conn, 2, 1)['total'], 0)

    def test_scheduled_review_rotation_is_independent_and_survives_restart(self):
        with patch.object(service,'read_platform',return_value=('c',['b','a','c'])):
            self.assertEqual(service.collection_account(1),'c')
            self.assertEqual(service.collection_account(1,review=True),'b')
            self.assertEqual(service.collection_account(1),'b')
            self.assertEqual(service.collection_account(1,review=True),'a')
            service.setup()
            self.assertEqual(service.collection_account(1,review=True),'c')
            self.assertEqual(service.collection_account(1,review=True),'b')
            self.assertEqual(service.collection_account(2,review=True),'b')

    def test_scheduled_review_rotation_works_with_fixed_collection_and_new_order(self):
        with service.db() as conn:
            service.action(conn,1,{'action':'account_rotation','rotation':False})
        with patch.object(service,'read_platform',return_value=('c',['b','a','c'])):
            self.assertEqual(service.collection_account(1),'c')
            self.assertEqual(service.collection_account(1,review=True),'b')
            self.assertEqual(service.collection_account(1,review=True),'a')
            self.assertEqual(service.collection_account(1),'c')
        with patch.object(service,'read_platform',return_value=('b',['c','a'])):
            # 请求中的当前选择必须属于规划结果，失效计划不能推进位置。
            with self.assertRaises(ValueError):
                service.collection_account(1,review=True)
        with patch.object(service,'read_platform',return_value=('a',['c','a'])):
            self.assertEqual(service.collection_account(1,review=True),'c')
        with patch.object(service,'read_platform',return_value=('a',['c'])):
            with self.assertRaises(ValueError):
                service.collection_account(1,review=True)

    def test_scheduled_review_pins_account_across_batches_and_keeps_shared_samples(self):
        import heat_history
        now=int(time.time())
        with service.db() as conn:
            for number in range(6):
                service.store_reading(conn,1,item(str(800001+number)),now-86400,'首页采集',service.DEFAULT)
            heat_history.set_enabled(conn,1,True,now-86400)
        calls=[]
        def details(uid,**options):
            calls.append(options['expected_account'])
            return options['expected_account'],[item(key,want_count=20) for key in options['ids']],None
        with patch.object(service,'read_platform',return_value=('c',['b','a','c'])) as plan, \
                patch.object(service,'read_batch',side_effect=details),patch.object(service.time,'sleep'):
            message,status=service.review_heat(1,True)
            self.assertEqual(status,'done')
            self.assertIn('复查账号 b',message)
            self.assertEqual(calls,['b','b'])
            plan.assert_called_once_with(1,mode='account_plan',requested_account='')
            # 手动复查使用明确选择的账号，不推进定时复查轮询位置。
            calls.clear()
            service.review_heat(1,False,account='c')
            self.assertEqual(calls,['c','c'])
            self.assertEqual(service.collection_account(1,review=True),'a')
        with service.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM products WHERE uid=1').fetchone()[0],6)

    def test_empty_paused_or_disabled_reviews_do_not_advance_rotation(self):
        with patch.object(service,'collection_account') as plan:
            self.assertEqual(service.review_heat(1,True)[1],'done')
            with service.db() as conn:
                conn.execute('INSERT INTO heat_tracking VALUES(1,1,0)')
            self.assertEqual(service.review_heat(1,True)[1],'done')
            with service.db() as conn:
                service.store_reading(conn,1,item('800001'),int(time.time())-86400,'首页采集',service.DEFAULT)
            with patch.object(service,'paused_message',return_value='暂停中'):
                self.assertEqual(service.review_heat(1,True)[1],'blocked')
            with patch.object(service,'review_pause_requested',return_value=True):
                self.assertEqual(service.review_heat(1,True)[0],'已暂停复查')
            plan.assert_not_called()

    def test_existing_account_policy_migration_preserves_collection_cursor(self):
        with service.db() as conn:
            conn.execute('DROP TABLE selection_accounts')
            conn.execute("CREATE TABLE selection_accounts(uid INTEGER PRIMARY KEY,rotation INTEGER NOT NULL DEFAULT 1,anchor TEXT NOT NULL DEFAULT '',last_account TEXT NOT NULL DEFAULT '')")
            conn.execute("INSERT INTO selection_accounts VALUES(1,1,'b','a')")
        service.setup()
        service.setup()
        with patch.object(service,'read_platform',return_value=('b',['b','a','c'])):
            self.assertEqual(service.collection_account(1),'c')
            self.assertEqual(service.collection_account(1,review=True),'b')

    def test_six_accounts_despite_changing_current_and_manual_scheduled_mix(self):
        accounts=list('abcdef')
        seen=[]
        def read(uid,mode,requested_account):
            self.assertEqual(mode,'account_plan')
            return requested_account or 'd',accounts
        def collect(uid,options,account):
            seen.append(account)
            return '完成','done'
        with patch.object(service,'read_platform',side_effect=read),patch.object(service,'collect_sample',side_effect=collect):
            for n in range(12):
                if n in (2,7):
                    service.setup()
                requested='b' if n%2==0 else None
                with service.db() as c:
                    service.action(c,1,dict(action='account_rotation',rotation=True))
                    service.enqueue(c,1,'sample',dict(account=requested),None if requested else str(n))
                    job=service.claim_job(c)
                message,status=service.run_job(job)
                with service.db() as c:
                    c.execute('UPDATE jobs SET state=?,message=? WHERE id=?',(status,message,job['id']))
                    self.assertEqual(c.execute('SELECT sample_account FROM jobs WHERE id=?',(job['id'],)).fetchone()[0],seen[-1])
                if n%3==0:
                    service.collection_account(1,review=True)
        self.assertEqual(seen,list('bcdefabcdefa'))

    def test_migration_fills_gap_then_rotates_all_six(self):
        with service.db() as c:
            c.execute("INSERT INTO selection_accounts(uid,rotation,anchor,last_account) VALUES(1,1,'a','b')")
            for key in 'fabcdeab':
                c.execute("INSERT INTO jobs(uid,kind,args,state,message,created) VALUES(1,'sample','{}','done',?,1)",('完成 · 采集账号 '+key,))
            c.execute("INSERT INTO jobs(uid,kind,args,state,message,created) VALUES(2,'sample','{}','done','完成 · 采集账号 f',1)")
        with patch.object(service,'read_platform',return_value=('a',list('abcdef'))):
            self.assertEqual([service.collection_account(1) for i in range(7)],list('fabcdef'))
            self.assertEqual(service.collection_account(2),'a')

    def test_new_account_not_skipped_when_order_changes(self):
        with patch.object(service,'read_platform',return_value=('a',list('abc'))):
            self.assertEqual(service.collection_account(1),'a')
        with patch.object(service,'read_platform',return_value=('a',list('cbad'))):
            self.assertEqual([service.collection_account(1) for i in range(3)],list('dcb'))
