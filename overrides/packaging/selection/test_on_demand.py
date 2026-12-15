"""检查网盘交付证据与全站榜、历史数据的隔离。"""
import unittest
import market

class DeliveryTests(unittest.TestCase):
    def test_cloud_delivery_must_be_explicit(self):
        for text in ('百度网盘发货','不发实物，百度网盘发货','度盘秒发','发货方式：百度网盘','百度网盘分享链接','百度网盘和夸克均可，发货方式：百度网盘'):
            self.assertTrue(market.cloud_delivery_evidence(dict(title='电子版图纸 PDF',description=text)),text)
        for text in ('不提供百度网盘，夸克网盘发货','发货方式：夸克网盘','购买后发送网盘链接','夸克网盘链接','百度网盘会员，夸克网盘发货','百度网盘不支持，只发夸克','百度网盘链接已过期','不通过百度网盘发货','百度网盘发货教程'):
            self.assertIsNone(market.cloud_delivery_evidence(dict(title='电子图纸 PDF',description=text)),text)
        for title,desc in [('水杯','百度网盘发货'),('代操作 PDF','百度网盘链接'),('纸质教程附赠电子档','百度网盘发货'),('PDF','自动发货'),('电子书','百度网盘'),('PDF','不支持网盘发货'),
                           ('PDF','网盘链接已失效'),('PDF','百度网盘链接，已失效'),('纸质教材','百度网盘发货'),('百度网盘会员','网盘链接'),
                           ('文档','附赠百度网盘链接')]:
            self.assertIsNone(market.cloud_delivery_evidence(dict(title=title,description=desc)))
