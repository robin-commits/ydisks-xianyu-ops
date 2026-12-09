import datetime as dt
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import service
import sitewide


def listing(n, **overrides):
    return dict(dict(item_id=str(100000+n),seller_id='123456',title='测试图纸 PDF',description='百度网盘发货',
                     price='1',price_kind='fixed',status='在售',want_count=n,collect_count=n,browse_count=n),**overrides)


class RankingTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog=Path(temp.name)/'catalog.sqlite'
        for mock in (patch.object(sitewide,'CATALOG',self.catalog),patch.object(service,'DATABASE',str(Path(temp.name)/'service.sqlite'))):
            mock.start()
            self.addCleanup(mock.stop)
        service.setup()

    def install(self, rows, **overrides):
        blob=b''.join(json.dumps(r,ensure_ascii=False).encode()+b'\n' for r in rows)
        args=dict(sha256=hashlib.sha256(blob).hexdigest(),expected=len(rows),as_of=1700000000,
                  source_url='https://example.org/coverage')
        sitewide.build(io.BytesIO(blob),self.catalog,**(args|overrides))

    def test_full_filter_precedes_limit_all_sorts_and_ties(self):
        rows=[listing(i,description='仅邮件发货',want_count=999) for i in range(1,101)]
        rows+=[listing(101,price='0.49'),listing(102,price='5.01'),listing(103,price='0.50',want_count=15),
               listing(104,price='5',want_count=15,collect_count=0),listing(105,want_count=0,browse_count=500)]
        self.install(rows)
        for metric,first in [('want_count','100103'),('collect_count','100105'),('browse_count','100105')]:
            b=sitewide.view(dict(sort=metric))
            self.assertEqual((b['available'],b['total'],b['eligible'],b['items'][0]['item_id']),(True,105,3,first))
        self.assertEqual(sitewide.view(dict(minimum='0.501',maximum='4.999'))['eligible'],1)

    def test_missing_zero_and_no_source_distinct(self):
        self.assertFalse(sitewide.view({})['available'])
        self.install([listing(1,browse_count=None),listing(2,price='10')])
        b=sitewide.view({})
        self.assertEqual((b['missing'],b['eligible'],b['items']),(1,1,[]))
        b=sitewide.view(dict(minimum='2'))
        self.assertEqual((b['available'],b['missing'],b['eligible'],b['items']),(True,0,0,[]))

    def test_invalid_replacements_preserve_snapshot(self):
        self.install([listing(1)])
        self.install([listing(1)])
        for rows,options in [([listing(1)],{'expected':2}),([listing(1)],{'sha256':'0'*64}),
                ([listing(2)],{}),([listing(2)],{'as_of':1699990000}),([listing(1),listing(1)],{}),
                ([listing(2,price='1.123')],{}),([listing(2,status='已售')],{}),([listing(2,description=None)],{}),
                ([listing(2,want_count='100+')],{}),([listing(2)],{'source_url':'https://example.org/?token=x'})]:
            with self.assertRaises(ValueError):
                self.install(rows,**options)
            self.assertEqual(sitewide.view({})['items'][0]['item_id'],'100001')
        self.install([listing(3)],as_of=1700000300)
        self.assertEqual(sitewide.view({})['items'][0]['item_id'],'100003')

    def test_schedule_uses_own_strategy_and_idempotent_observation(self):
        self.install([listing(1),listing(2,price='8')])
        now=dt.datetime(2026,12,7,9,0,tzinfo=service.SHANGHAI)
        with service.db() as db:
            service.action(db,1,dict(action='save',options=dict(weekdays=[0],minimum='7',maximum='10')))
            service.schedule(db,now)
            service.schedule(db,now)
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
            job=db.execute('SELECT * FROM jobs').fetchone()
        with patch.object(service,'read_platform',side_effect=AssertionError('无需访问闲鱼')):
            self.assertEqual(service.run_job(job)[1],'done')
            self.assertEqual(service.run_job(job)[1],'done')
        with service.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM heat_samples').fetchone()[0],1)
            self.assertEqual(service.state(db,1)['ranking_source']['items'][0]['item_id'],'100002')
            self.assertEqual(service.action(db,1,dict(action='sitewide_product',item='100002'))['product']['seller_id'],'123456')
            with self.assertRaises(ValueError):
                service.action(db,2,dict(action='sitewide_product',item='100002'))
