"""检查网盘交付证据与全站榜、历史数据的隔离。"""
import unittest
import market

class DeliveryTests(unittest.TestCase):
    def test_cloud_delivery_must_be_explicit(self):
        for text in ('百度网盘发货','度盘秒发','发货方式：夸克网盘','购买后发送网盘链接'):
            self.assertTrue(market.cloud_delivery_evidence(dict(title='电子版图纸 PDF',description=text)),text)
        for title,desc in [('PDF','自动发货'),('电子书','百度网盘'),('PDF','不支持网盘发货'),
                           ('PDF','网盘链接已失效'),('纸质教材','百度网盘发货'),('百度网盘会员','网盘链接'),
                           ('文档','附赠百度网盘链接')]:
            self.assertIsNone(market.cloud_delivery_evidence(dict(title=title,description=desc)))
