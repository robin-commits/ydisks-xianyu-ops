"""隔离读取器的会话恢复、保存和异常退出回归，不访问真实平台。"""
import importlib.util
import sys
import types
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


class BrowserSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.view = types.SimpleNamespace(_view_result=lambda raw, item_id: raw,
                                          _run=AsyncMock(return_value={'item_id': '100001'}))
        item_module = types.ModuleType('goofish_cli.commands.item')
        item_module.view = self.view
        api = types.ModuleType('playwright.async_api')
        api.async_playwright = MagicMock()
        api.TimeoutError = type('BrowserTimeout', (Exception,), {})
        modules = {'goofish_cli.commands': types.ModuleType('goofish_cli.commands'),
                   'goofish_cli.commands.item': item_module,
                   'playwright': types.ModuleType('playwright'), 'playwright.async_api': api}
        with patch.dict(sys.modules, modules):
            spec = importlib.util.spec_from_file_location('isolated_selection_reader', Path(__file__).with_name('cli_read.py'))
            self.reader = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.reader)
        self.state = dict(cookies=[dict(name='token', value='updated', domain='.goofish.com', path='/',
                                       httpOnly=True, secure=True, expires=1999999999, sameSite='Lax')],
                          origins=[dict(origin='https://www.goofish.com', localStorage=[dict(name='marker', value='saved')], indexedDB=[])])
        self.context = types.SimpleNamespace(add_cookies=AsyncMock(), storage_state=AsyncMock(return_value=self.state))
        self.browser = types.SimpleNamespace(new_context=AsyncMock(return_value=self.context), close=AsyncMock())
        engine = types.SimpleNamespace(chromium=types.SimpleNamespace(launch=AsyncMock(return_value=self.browser)))
        @asynccontextmanager
        async def playwright():
            yield engine
        self.patches = [patch.object(self.reader, 'async_playwright', playwright),
                        patch.object(self.reader, 'product', lambda raw, item_id: raw),
                        patch.object(self.reader, 'Path')]
        for mock in self.patches:
            mock.start()
            self.addCleanup(mock.stop)
        self.reader.Path.return_value.glob.return_value = [Path('/tmp/fake-chrome')]

    def job(self, **extra):
        return dict(dict(mode='item', item='100001', cookie='token=initial', account='account-test'), **extra)

    async def test_saves_scoped_cookie_storage_and_restores_next_context(self):
        job = self.job()
        await self.reader.read(job)
        self.assertEqual(job['_storage_state'], self.state)
        self.context.add_cookies.assert_awaited_once()
        next_job = self.job(storage_state=job['_storage_state'])
        self.context.add_cookies.reset_mock()
        await self.reader.read(next_job)
        self.browser.new_context.assert_awaited_with(storage_state=self.state)
        self.context.add_cookies.assert_not_awaited()
        self.assertEqual(self.browser.close.await_count, 2)

    async def test_failed_read_closes_browser_without_saving(self):
        job = self.job()
        self.view._run.side_effect = self.reader.PlatformStop('VERIFY_REQUIRED')
        with self.assertRaises(self.reader.PlatformStop):
            await self.reader.read(job)
        self.assertNotIn('_storage_state', job)
        self.context.storage_state.assert_not_awaited()
        self.browser.close.assert_awaited_once()

    async def test_partial_batch_never_replaces_successful_session(self):
        job = self.job(mode='detail_batch', ids=['100001', '100002'])
        self.view._run.side_effect = [{'item_id': '100001'}, self.reader.PlatformStop('RATE_LIMITED')]
        result = await self.reader.read(job)
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(result['stopped'], 'RATE_LIMITED')
        self.assertNotIn('_storage_state', job)
        self.context.storage_state.assert_not_awaited()
        self.browser.close.assert_awaited_once()

    async def test_missing_detail_never_saves_incomplete_batch(self):
        job = self.job(mode='detail_batch', ids=['100001'])
        self.view._run.return_value = None
        await self.reader.read(job)
        self.assertNotIn('_storage_state', job)
        self.context.storage_state.assert_not_awaited()

    async def test_export_failure_preserves_business_result(self):
        job = self.job()
        self.context.storage_state.side_effect = RuntimeError('fixture export failure')
        self.assertEqual(await self.reader.read(job), {'item_id': '100001'})
        self.assertNotIn('_storage_state', job)
        self.browser.close.assert_awaited_once()

    def test_state_limits_and_origin_isolation(self):
        state = dict(cookies=self.state['cookies'] + [dict(domain='evilgoofish.com')],
                     origins=self.state['origins'] + [dict(origin='https://goofish.com.evil.test'), dict(origin='http://www.goofish.com')])
        self.assertEqual(self.reader.scoped_storage_state(state), self.state)
        self.assertIsNone(self.reader.scoped_storage_state(None))
        self.assertIsNone(self.reader.scoped_storage_state(dict(cookies=[{}] * 513, origins=[])))
        self.assertIsNone(self.reader.scoped_storage_state(dict(cookies=[], origins=[{}] * 33)))
        self.assertIsNone(self.reader.scoped_storage_state(dict(cookies=[], origins=['invalid'])))
        self.assertIsNone(self.reader.scoped_storage_state(dict(cookies=[], origins=[], oversized='x' * 1048576)))

    async def test_seller_and_related_only_take_platform_item_links(self):
        urls=[]
        @asynccontextmanager
        async def page():
            tab=MagicMock()
            async def goto(url,**kwargs):
                urls.append(url)
                tab.url=url
                return types.SimpleNamespace(status=200)
            tab.goto=goto
            links=tab.locator.return_value
            links.first.wait_for=AsyncMock()
            links.evaluate_all=AsyncMock(return_value=[dict(url='https://www.goofish.com/item?id=123456'),
                dict(url='https://www.goofish.com/item?id=876543'),dict(url='https://example.org/item?id=123451')])
            yield tab
        with patch.object(self.reader.asyncio,'sleep',new_callable=AsyncMock):
            cards=await self.reader.linked_cards(page,dict(item='123456',seller='234567'))
        self.assertEqual([c['origin'] for c in cards],['seller','related'])
        self.assertEqual([c['item_id'] for c in cards],['876543','876543'])
        self.assertEqual(urls,['https://www.goofish.com/personal?userId=234567','https://www.goofish.com/item?id=123456'])

    async def test_several_leads_deduplicate_before_details_and_stop_together(self):
        seeds=[dict(seller=str(200000+i),item=str(100000+i)) for i in range(3)]
        home=[dict(item_id='300000')]
        first=[dict(item_id='300000',origin='seller'),dict(item_id='300001',origin='related')]
        second=[dict(item_id='300001',origin='seller'),dict(item_id='300002',origin='seller')]
        with patch.object(self.reader,'linked_cards',new_callable=AsyncMock,side_effect=[first,second,[]]) as fetch:
            await self.reader.expand_cards(None,home,seeds)
            self.assertEqual(fetch.await_count,3)
            self.assertEqual([c.get('lead') for c in home],[None,'200000','200001'])
            self.assertEqual([c['item_id'] for c in home],['300000','300001','300002'])
            for invalid in [seeds+seeds[:1],[seeds[0],seeds[0]]]:
                with self.assertRaises(ValueError):
                    await self.reader.expand_cards(None,[],invalid)
            self.assertEqual(fetch.await_count,3)
        with patch.object(self.reader,'linked_cards',new_callable=AsyncMock,
                          side_effect=[first,self.reader.PlatformStop('VERIFY_REQUIRED'),[]]) as fetch:
            with self.assertRaises(self.reader.PlatformStop):
                await self.reader.expand_cards(None,[],seeds)
            self.assertEqual(fetch.await_count,2)

    async def test_recommendations_combine_home_seller_related_and_search(self):
        paths=[]
        tab=MagicMock()
        tab.frames=[]
        tab.close=AsyncMock()
        links=tab.locator.return_value
        links.first.wait_for=AsyncMock()
        links.inner_text=AsyncMock(return_value='匹配的商品')
        async def goto(url,**kwargs):
            tab.url=url
            paths.append(self.reader.urlsplit(url).path)
            ids=['100002',str(100001+len(paths))]
            links.evaluate_all=AsyncMock(return_value=[
                dict(url='https://www.goofish.com/item?id='+k,text='天文课件 ¥1') for k in ids])
            return types.SimpleNamespace(status=200)
        tab.goto=goto
        self.context.new_page=AsyncMock(return_value=tab)
        job=self.job(mode='recommendations',explore=[dict(seller='330001',item='100001')],
                     queries=['天文课件','地理课件'])
        with patch.object(self.reader.asyncio,'sleep',new_callable=AsyncMock):
            result=await self.reader.read(job)
        self.assertEqual(paths,['/','/personal','/item','/search','/search'])
        self.assertIsNone(result['stopped'])
        self.assertEqual([r['item_id'] for r in result['rows']],['100002','100003','100004','100005','100006'])
        self.assertEqual([r.get('origin','home') for r in result['rows']],['home','seller','related','query','query'])
        self.assertEqual([r.get('lead') for r in result['rows']],[None,'330001','330001',None,None])

    async def test_topic_search_stays_on_platform_and_preserves_verified_stops(self):
        urls=[]
        tab=MagicMock()
        @asynccontextmanager
        async def page():
            yield tab
        async def goto(url,**kwargs):
            tab.url=url
            urls.append(url)
            return types.SimpleNamespace(status=200)
        tab.goto=goto
        links=tab.locator.return_value
        links.first.wait_for=AsyncMock()
        links.inner_text=AsyncMock(return_value='匹配的商品')
        links.evaluate_all=AsyncMock(return_value=[dict(url='https://www.goofish.com/item?id=123456'),
            dict(url='https://www.goofish.com/item?id=876543'),dict(url='https://example.org/item?id=123451')])
        home=[dict(item_id='123456')]
        with patch.object(self.reader.asyncio,'sleep',new_callable=AsyncMock):
            for bad in (['https://example.org/'],['测试资料1234567'],['天文课件']*3):
                with self.assertRaises(ValueError):
                    await self.reader.query_cards(page,queries=bad,home=home)
            self.assertFalse(urls)
            await self.reader.query_cards(page,queries=['天文课件','地理课件'],home=home)
            self.assertEqual([r['item_id'] for r in home],['123456','876543'])
            self.assertEqual(home[-1]['origin'],'query')
            self.assertEqual(len(urls),2)
            self.assertTrue(all(x.startswith('https://www.goofish.com/search?q=') for x in urls))
            links.inner_text=AsyncMock(return_value='暂无相关结果')
            empty=[]
            await self.reader.query_cards(page,queries=['天文课件'],home=empty)
            self.assertFalse(empty)
            links.inner_text=AsyncMock(return_value='安全验证')
            with self.assertRaises(self.reader.PlatformStop):
                await self.reader.query_cards(page,queries=['天文课件','地理课件'],home=empty)
            self.assertEqual(len(urls),4)
            tab.goto=AsyncMock(return_value=types.SimpleNamespace(status=429))
            with self.assertRaises(self.reader.PlatformStop) as err:
                await self.reader.query_cards(page,queries=['天文课件','地理课件'],home=empty)
            self.assertEqual(err.exception.code,'RATE_LIMITED')
            self.assertEqual(tab.goto.await_count,1)
