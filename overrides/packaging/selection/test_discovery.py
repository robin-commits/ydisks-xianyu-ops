"""旧排期和旧调用都不能重新启动关键词选品。"""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import market
import service

class SourceTests(unittest.TestCase):
    def test_migration_and_retired_entrypoints(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(service,'DATABASE',str(Path(tmp)/'selection.db')):
            service.setup()
            opts = dict(keyword='旧词',topics=['电子书'],category='电子书',minimum='0',maximum='5',weekdays=[0],at='09:00')
            with service.db() as db:
                db.execute('PRAGMA user_version=3')
                db.execute('CREATE TABLE discovery_terms(term TEXT)')
                db.execute('INSERT INTO config VALUES(1,?)',(json.dumps(opts),))
                db.execute('INSERT INTO config VALUES(2,?)',(json.dumps(dict(opts,minimum='1.25')),))
                db.execute('INSERT INTO schedules VALUES(1,?,?,1)',('legacy',json.dumps(opts)))
                service.enqueue(db,1,'search',opts)
            service.setup()
            with service.db() as db, patch.object(service,'read_platform',side_effect=AssertionError('不能访问闲鱼')):
                state=service.state(db,1)
                self.assertEqual(state['options']['minimum'],'0.5')
                self.assertEqual(service.state(db,2)['options']['minimum'],'1.25')
                self.assertFalse(state['ranking_source']['available'])
                self.assertFalse({'topics','keyword','category'} & state['options'].keys())
                self.assertEqual(state['schedules'][0]['options'],market.strategy(opts))
                self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE name='discovery_terms'").fetchone()[0],0)
                with self.assertRaisesRegex(ValueError,'全站'):
                    service.action(db,1,{'action':'search','options':opts})
                service.schedule(db,dt.datetime(2026,12,7,9,0,tzinfo=service.SHANGHAI))
                job=db.execute('SELECT * FROM jobs').fetchone()
                self.assertEqual(job['state'],'blocked')
                self.assertEqual(service.run_job(job)[1],'blocked')
                self.assertEqual([r[0] for r in db.execute('SELECT kind FROM jobs ORDER BY id')],['search','sample'])

    def test_historical_items_are_separate_filtered_and_sorted(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(service,'DATABASE',str(Path(tmp)/'selection.db')):
            service.setup()
            def row(key,price,desc,wants,views):
                return dict(item_id=key,title='图纸 PDF',description=desc,price=price,status='在售',price_kind='fixed',
                            want_count=wants,collect_count=None,browse_count=views)
            with service.db() as db:
                service.save_board(db,1,dict(sort='want_count',captured=123,query='旧词'),[
                    row('100001','0.50','度盘秒发',5,14),row('100002','5','百度网盘发货',7,8),
                    row('100003','0.49','网盘发货',900,900),row('100004','3','自动发货',999,999)])
                board=service.state(db,1)
                self.assertEqual([r['item_id'] for r in board['ranked']],['100002','100001'])
                self.assertNotIn('query',board['snapshot'])
                self.assertFalse(board['ranking_source']['available'])
                service.action(db,1,dict(action='save_defaults',options={'sort':'browse_count'}))
                self.assertEqual(service.state(db,1)['ranked'][0]['item_id'],'100001')
                self.assertEqual(service.state(db,2)['ranked'],[])
