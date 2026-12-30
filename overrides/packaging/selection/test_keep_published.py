"""保护成功发布的来源，同时保留未发布商品的淘汰顺序。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sample_board
import service
from test_heat_history import item


class PublishedHistoryTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder=Path(directory.name)
        for name,value in [('DATABASE',str(folder/'selection')),('PUBLISH_DATABASE',(folder/'main').as_uri()+'?mode=ro')]:
            mock=patch.object(service,name,value)
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()
        with sqlite3.connect(folder/'main') as publisher:
            publisher.executescript("""
                CREATE TABLE item_publish_batches(id,user_id,total_count,status);
                CREATE TABLE item_publish_batch_rows(batch_id,cookie_id,status,item_id,error_message,failure_kind);
                INSERT INTO item_publish_batches VALUES ('s',1,1,'success'),('f',1,1,'failed'),('x',2,1,'success');
                INSERT INTO item_publish_batch_rows VALUES ('s','A','success','9123','',''),
                    ('f','B','failed','','',''), ('x','A','success','9134','','');
            """)
        publisher.close()
        with service.db() as c, patch.object(service.time,'time',return_value=1700000000):
            for n in range(100001,100006):
                service.store_reading(c,1,item(n),1700000000+n,'首页采集',service.DEFAULT)
            c.executemany('INSERT INTO listings VALUES(1,?,?,?)',[
                ('100001','A','s'),('100001','B','f'),('100002','B','f'),('100003','A','x'),('100004','B','s')])

    def test_limit_and_user_scope(self):
        with service.db() as c, patch.object(sample_board,'HISTORY_LIMIT',1):
            self.assertEqual(service.protected_history(c,1),{'100001'})
            sample_board.prune_history(c,1,1800000000,service.protected_history)
            self.assertCountEqual([r['item_id'] for r in sample_board.history(c,1,1)['items']],['100005','100001'])
            self.assertEqual(c.execute('SELECT count(*) FROM listings').fetchone()[0],5)
            self.assertEqual(c.execute("SELECT count(*) FROM heat_samples WHERE item='100001'").fetchone()[0],1)

    def test_no_cleanup_during_outage(self):
        with service.db() as c, patch.object(service,'listing_results',side_effect=sqlite3.OperationalError()):
            sample_board.discard(c,1,'100001',service.protected_history)
            self.assertEqual(sample_board.history(c,1,1)['total'],5)

    def test_duplicate_marker_excludes_success_only(self):
        with service.db() as c:
            c.execute('UPDATE collection_history SET current=1')
            candidates=[({'item_id':key},'100005') for key in ('100001','100002')]
            with patch.object(sample_board,'distinct_details',return_value=candidates):
                sample_board.reconcile_current(c,1,service.DEFAULT,service.protected_history)
            self.assertEqual([r[0] for r in c.execute('SELECT item FROM sample_duplicates')],['100002'])
            sample_board.discard(c,1,'100001',service.protected_history)
            sample_board.discard(c,1,'100002',service.protected_history)
            self.assertEqual([r[0] for r in c.execute("SELECT item FROM collection_history WHERE item IN ('100001','100002')")],['100001'])

    def test_same_resource_across_sellers_only_affects_display_for_published_account(self):
        title='海岛植物水彩临摹素材合集'
        description=('包含热带植物叶片与枝干的分层水彩源文件、手绘线稿和配色说明。'
                     '每幅插画均配有绘制步骤和练习用空白底稿，可在平板或电脑上临摹，另附打印设置指南。')
        with service.db() as c:
            for n,headline in [(100001,'限时特惠'+title+'[超便宜]'),
                               (100002,title+' 秒发 大优惠【夸盘度盘发货】'),
                               (100003,title),(100005,title+'下册')]:
                delivery='【度盘发货】' if n==100001 else ''
                body=item(n,title=headline,description=headline+delivery+description)
                c.execute("UPDATE products SET body=? WHERE uid=1 AND item=?",(json.dumps(body),str(n)))
            before=service.listing_results(c,1)
            rows=service.visible_listings(c,1)
            added=[r for r in rows if r not in before]
            self.assertEqual([(r['item'],r['target'],r['target_item']) for r in added],[('100002','A','9123')])
            self.assertIn(next(r for r in before if r['item']=='100002' and r['target']=='B'),rows)
            self.assertEqual(before,service.listing_results(c,1))
            self.assertEqual(service.protected_history(c,1),{'100001'})
            self.assertFalse(service.visible_listings(c,2))

    def test_same_title_alone_or_different_specs_do_not_imply_publication(self):
        title='水彩绘画全流程讲解视频'
        content='本课程配有线稿、上色过程、叠色要领和高光细节的讲解，附绘画练习与配色示范。'
        with service.db() as c:
            for n,desc in [(100001,content*2+'上册'),(100002,content*2+'下册'),
                           (100003,''),(100004,content*2+'上册'),(100005,'仅有目录')]:
                c.execute("UPDATE products SET body=? WHERE uid=1 AND item=?",
                          (json.dumps(item(n,title=title,description=desc)),str(n)))
            # 只有 A 成功且存在目标商品 ID，B 的批次账号不符。
            before=service.listing_results(c,1)
            extra=[r for r in service.visible_listings(c,1) if r not in before]
            self.assertEqual([(r['item'],r['target']) for r in extra],[('100004','A')])

    def test_no_guessed_link_for_brief_or_ambiguous_matches(self):
        links=[dict(item=str(n),target='A',row_status='success',target_item=str(n+10),batch=str(n))
               for n in (100001,100002)]
        with service.db() as c, patch.object(service,'listing_results',side_effect=lambda *_: links.copy()):
            for detail in ('网盘发货','插画练习图层与配色指南'*10):
                for n in (100001,100002,100005):
                    body=item(n,title='植物绘画入门课程素材包',description=detail)
                    c.execute("UPDATE products SET body=? WHERE uid=1 AND item=?",(json.dumps(body),str(n)))
                self.assertEqual(service.visible_listings(c,1),links)
                if len(detail)<60:
                    first=links.pop()
                    self.assertEqual(service.visible_listings(c,1),links)
                    links.append(first)
