"""不同来源、不同链接、同一资源的采集回归。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import explore
import market
import resource_match
import sample_board
import service
from test_sample_board import item


TITLE = '海岛植物水彩插画临摹素材合集'
DETAIL = '百度网盘发货。含全套热带植物手绘图稿、原创水彩线稿和演示文件，按叶片与枝干分类，附调色说明及分层源文件。'


def resource(key, title=TITLE, **kwargs):
    return item(str(key), title=title, **dict(dict(description=DETAIL), **kwargs))


class ResourceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for mock in (patch.object(service, 'DATABASE', str(Path(folder.name)/'db')),
                     patch.object(service.time, 'sleep')):
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()

    def test_rename_requires_real_content_and_preserves_variants(self):
        index = resource_match.ResourceIndex()
        index.add(resource(100001))
        self.assertEqual(index.match(resource(100002, '限时特惠 '+TITLE+'【百度网盘秒发】')), '100001')
        self.assertEqual(index.match(resource(100003, TITLE+'完整版', seller_id='987')), '100001')
        self.assertIsNone(index.match(resource(100004, TITLE+'完整版', description='百度网盘发货')))
        self.assertIsNone(index.match(resource(100005, '海岛植物水彩插画临摹…')))
        for a, b in [('Mac', 'Win'), ('2.0', '20'), ('2025', '2026'), ('上册', '下册'),
                     ('一年级', '二年级'), ('C++', 'C'), ('基础版', '专业版')]:
            with self.subTest(variant=a):
                old = resource_match.ResourceIndex()
                old.add(resource(111111, TITLE+a))
                self.assertIsNone(old.match(resource(111112, TITLE+b)))

    def test_short_titles_require_details_and_activity_is_not_part_of_title(self):
        index = resource_match.ResourceIndex()
        index.add(resource(100001, '风筝设计图纸'))
        self.assertIsNone(index.match(resource(100002, '风筝设计图纸', description='百度网盘发货')))
        self.assertEqual(index.match(resource(100002, '风筝设计图纸')), '100001')
        self.assertEqual(resource_match.title_key(resource(100003, TITLE+' 1.2万人想要')), TITLE)

    def test_cards_reallocate_checks_across_accounts_and_sources(self):
        with service.db() as conn:
            service.store_reading(conn, 1, resource(100001), 100, '首页采集', market.DEFAULT, current=True)
            service.upsert(conn, 1, resource(100002, '户外露营用品图标素材包'), True)
            cards = [resource(200001, '【限时特惠】'+TITLE, origin='home'),
                     resource(200002, '户外露营用品图标素材包', origin='related'),
                     resource(200003, '厨房餐具线稿图标素材包', price='69', interest=900),
                     resource(200004, '厨房餐具线稿图标素材包', interest=22),
                     resource(200005, '厨房餐具线稿图标素材包', interest=30, origin='seller'),
                     resource(200006, '厨房餐具线稿图标素材包…')]
            picked, _, stats = sample_board.detail_plan(conn, 1, cards, market.DEFAULT, 101)
            self.assertEqual(stats['archived'], 2)
            self.assertCountEqual(picked, ['200005', '200006'])
            self.assertEqual(len(sample_board.detail_plan(conn, 2, cards, market.DEFAULT, 101)[0]), 4)
            conn.execute("INSERT INTO selection_origins VALUES(1,'300000','首页采集',90)")
            self.assertFalse(sample_board.detail_plan(conn, 1, [resource(300000, '新标题')], market.DEFAULT, 101)[0])

    def test_after_screen_keep_best_real_detail_and_do_not_credit_duplicates(self):
        rows = [resource(200000, TITLE+'完整版'), resource(200001, '林地动物版画高清素材包', want_count=2),
                resource(200002, '林地动物版画高清素材包', want_count=8),
                resource(200003, '林地动物版画高清素材包', want_count=100, price='20'),
                resource(200004, '林地动物版画高清素材包', want_count=None, browse_count=999999),
                resource(200005, '林地动物版画高清素材包', want_count=50, description='夸克网盘发货')]
        with service.db() as conn:
            service.store_reading(conn, 1, resource(100001), 100, '首页采集', market.DEFAULT)
        def read(uid, mode, **job):
            if mode == 'recommendations':
                return 'next', [dict(item_id=r['item_id'], title='素材…') for r in rows], None
            return 'next', [r for r in rows if r['item_id'] in job['ids']], None
        with patch.object(service, 'read_batch', side_effect=read):
            self.assertEqual(service.collect_sample(1, market.DEFAULT, 'next')[1], 'done')
        with service.db() as conn:
            board = sample_board.board(conn, 1, market.DEFAULT)
            self.assertEqual([i['item_id'] for i in board['items']], ['200002'])
            self.assertEqual((board['eligible'], board['missing']), (1, 0))
            self.assertEqual(tuple(conn.execute('SELECT sum(checked),sum(ranked) FROM selection_yields').fetchone()), (6, 1))
            self.assertEqual(conn.execute('SELECT count(*) FROM products').fetchone()[0], 2)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0], 2)
            self.assertEqual(sample_board.history(conn, 1, 1)['total'], 1)

    def test_upgrade_keeps_originals_and_does_not_resurrect_aliases(self):
        now = 1750000000
        with service.db() as conn:
            for i in range(14):
                name = ['限时特惠８６００万+插图库【超便宜】', TITLE][i % 2] if i < 11 else '城市轨道交通路线图纸'+str(i)
                row = resource(100000+i, name, seller_id='11' if i < 2 else '22', images=['shared.jpg'])
                service.store_reading(conn, 1, row, now+i, '卖家主页', market.DEFAULT, current=i >= 2)
            conn.execute('INSERT INTO sample_status VALUES(1,?)', (now,))
            conn.execute('INSERT INTO sample_collection_counts VALUES(1,?,120,30,30,12)', (now,))
            conn.execute("INSERT INTO jobs(uid,kind,args,state,created,message) VALUES(1,'sample','{}','done',?,'本轮新增入榜 12 件')", (now-1,))
            conn.execute('PRAGMA user_version=14')
        service.setup()
        service.setup()
        with service.db() as conn:
            state = service.state(conn, 1)
            board = state['sample_board']
            self.assertEqual((board['eligible'], board['collection_counts']['ranked']), (3, 3))
            self.assertEqual(state['sample_job']['message'], '本轮新增入榜 3 件')
            self.assertEqual(conn.execute('SELECT message FROM jobs').fetchone()[0], '本轮新增入榜 12 件')
            self.assertEqual((state['history_total'], state['heat_history']['review_count']), (2, 5))
            self.assertEqual(conn.execute('SELECT count(*) FROM sample_duplicates').fetchone()[0], 9)
            self.assertEqual(conn.execute('SELECT count(*) FROM collection_history').fetchone()[0], 14)
            self.assertEqual(conn.execute('SELECT count(*) FROM heat_samples').fetchone()[0], 14)
            self.assertEqual(len(list(explore.inventory(conn, 1, market.DEFAULT))), 5)
        with patch.object(service, 'read_batch', return_value=('acct', [resource(300001)], None)) as read:
            self.assertEqual(service.collect_sample(1, market.DEFAULT)[1], 'done')
            self.assertEqual(read.call_count, 1)
        with service.db() as conn:
            self.assertEqual(sample_board.history(conn, 1, 1)['total'], 5)
            self.assertEqual(sample_board.board(conn, 1, market.DEFAULT)['items'], [])
