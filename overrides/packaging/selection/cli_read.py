"""使用 goofish-cli 的商品详情命令。按账号恢复和保存成功读取后的浏览器会话。"""
import asyncio
import json
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
import fcntl

vendor = Path(__file__).resolve().parent / "cli-runtime"
sys.path[:0] = [str(vendor / "goofish_cli-0.8.0-py3-none-any.whl"), str(vendor / "pure")]
from goofish_cli.commands.item import view
from goofish_cli.core.errors import AuthRequiredError, BlockedError, GoofishError, RiskControlError, RateLimitedError
from playwright.async_api import async_playwright, TimeoutError as BrowserTimeout
sys.path.append(str(Path(__file__).resolve().parent))
from market import product, PlatformStop, fill_detail_metrics
from sample_board import cards_from_links, MAX_LEADS

DENIED = re.compile("请使用正常浏览器访问闲鱼|非法访问|异常访问|安全验证|验证码校验")


def stop_code(exc):
    message = str(exc)
    if isinstance(exc, PlatformStop):
        return exc.code
    if isinstance(exc, RateLimitedError) or re.search(r'HTTP\s*429\b|FAIL_SYS_USER_LIMIT',message,re.I):
        return 'RATE_LIMITED'
    if isinstance(exc, AuthRequiredError) or 'SESSION_EXPIRED' in message.upper():
        return 'LOGIN_REQUIRED'
    if re.search(r'USER_VALIDATE|验证码页|要求安全验证',message,re.I):
        return 'VERIFY_REQUIRED'
    if isinstance(exc,(RiskControlError,BlockedError)) or re.search(r'非法访问|ILLEGAL_ACCESS|RGV587|触发风控',message,re.I):
        return 'PLATFORM_ACCESS_DENIED'
    if '搜索服务拒绝' in message:
        return 'UNCONFIRMED'
    return None


async def read_one(operation, timeout):
    try:
        return await asyncio.wait_for(operation, timeout)
    except (AuthRequiredError, BlockedError, RiskControlError, RateLimitedError):
        raise
    except (BrowserTimeout, asyncio.TimeoutError):
        return None
    except GoofishError as exc:
        code = stop_code(exc)
        if code:
            raise PlatformStop(code) from exc
        return None


async def detail_batch(ids, results, spaced=False):
    for pos,item_id in enumerate(ids):
        if spaced and pos:
            await asyncio.sleep(3)
        raw = await read_one(view._run(item_id), 35)
        if raw is not None:
            try:
                results.append(product(raw, item_id))
            except ValueError:
                continue


async def read_batch(job):
    # 遇验证或限流立即退出，已完整读取的页随停止原因一同返回。
    rows = []
    stopped = None
    try:
        await detail_batch(job['ids'], rows,job.get('spaced',False))
    except (PlatformStop, AuthRequiredError, RateLimitedError, BlockedError, RiskControlError) as exc:
        stopped = stop_code(exc)
    return dict(rows=rows, stopped=stopped)


def scoped_storage_state(state):
    """只保留闲鱼及其登录域的状态，限制单账号存储大小。"""
    if not isinstance(state, dict) or len(json.dumps(state).encode()) > 1024 * 1024:
        return None
    cookies, origins = state.get('cookies'), state.get('origins')
    if not isinstance(cookies, list) or not isinstance(origins, list) or len(cookies) > 512 or len(origins) > 32:
        return None
    def allowed(host):
        return any(host == domain or host.endswith('.' + domain) for domain in ('goofish.com', 'taobao.com'))
    if any(not isinstance(row, dict) for row in cookies + origins):
        return None
    return dict(cookies=[row for row in cookies if allowed(str(row.get('domain', '')).lstrip('.'))],
                origins=[row for row in origins if urlsplit(row.get('origin', '')).scheme == 'https'
                         and allowed(urlsplit(row.get('origin', '')).hostname or '')])


async def query_cards(open_page, *, queries, home):
    """只读取同域搜索首屏。无结果时不把推荐卡片当作该主题的需求。"""
    from urllib.parse import quote, parse_qs
    if not isinstance(queries,list) or len(queries)>2 or any(
            not isinstance(q,str) or not re.fullmatch('[a-zA-Z0-9一-鿿]{4,22}',q)
            or re.search('[0-9]{5}',q) for q in queries):
        raise ValueError('主题无效')
    seen = {r['item_id'] for r in home}
    for q in dict.fromkeys(queries):
        await asyncio.sleep(3)
        async with open_page() as page:
            try:
                response = await page.goto('https://www.goofish.com/search?q='+quote(q),
                                           wait_until='domcontentloaded')
                code = response.status if response else 0
                if code in (401,403,429):
                    raise PlatformStop({401:'LOGIN_REQUIRED',403:'PLATFORM_ACCESS_DENIED',429:'RATE_LIMITED'}[code])
                if code>=400:
                    continue
                links = page.locator('a[href*="/item?"],a[href^="item?"]')
                await links.first.wait_for(state='attached',timeout=8000)
            except BrowserTimeout:
                if '/login' in urlsplit(page.url).path:
                    raise PlatformStop('LOGIN_REQUIRED')
                continue
            url = urlsplit(page.url)
            if url.hostname!='www.goofish.com' or '/login' in url.path:
                raise PlatformStop('LOGIN_REQUIRED')
            if url.path.rstrip('/')!='/search' or parse_qs(url.query).get('q')!=[q]:
                continue
            text = await page.locator('body').inner_text(timeout=2000)
            if DENIED.search(text):
                raise PlatformStop('VERIFY_REQUIRED')
            if re.search('没有找到相关|暂无相关|未找到相关|换个关键词',text):
                continue
            raw = await links.evaluate_all('''nodes => nodes.slice(0,40).map(a=>({url:a.href,text:a.innerText,
                alt:a.querySelector('img')?.alt||''}))''')
            for card in cards_from_links(raw):
                if card['item_id'] not in seen:
                    home.append(dict(card,origin='query'))
                    seen.add(card['item_id'])


async def linked_cards(open_page,seed):
    """只看已渲染的闲鱼商品链接，不翻页，不执行搜索。"""
    if not re.fullmatch('[0-9]{6,24}',seed['item']) or not re.fullmatch('[0-9]{1,24}',seed['seller']):
        raise ValueError('来源无效')
    cards=[]
    for origin,path in [('seller','personal?userId='+seed['seller']),('related','item?id='+seed['item'])]:
        await asyncio.sleep(3)
        async with open_page() as page:
            response=await page.goto('https://www.goofish.com/'+path,wait_until='domcontentloaded')
            if response and response.status in (401,403,429):
                raise PlatformStop({401:'LOGIN_REQUIRED',403:'PLATFORM_ACCESS_DENIED',429:'RATE_LIMITED'}[response.status])
            if response and response.status>=400:
                continue
            links=page.locator('a[href*="/item?"],a[href^="item?"]')
            try:
                await links.first.wait_for(state='attached',timeout=8000)
            except BrowserTimeout:
                pass
            url=urlsplit(page.url)
            if '/login' in url.path or url.hostname!='www.goofish.com':
                raise PlatformStop('LOGIN_REQUIRED')
            if url.path.rstrip('/')!='/'+path.split('?')[0]:
                continue
            raw=await links.evaluate_all("""nodes => nodes.slice(0,60).map(a=>({url:a.href,text:a.innerText,
                alt:a.querySelector('img')?.alt||''}))""")
            cards.extend(dict(c,origin=origin) for c in cards_from_links(raw) if c['item_id']!=seed['item'])
    return cards


async def expand_cards(open_page, home, explore):
    """同一浏览器按顺序读取有限个已核验入口。首页和多个入口命中相同商品只保留一次。"""
    seeds = explore if isinstance(explore, list) else [explore]
    if not 1 <= len(seeds) <= MAX_LEADS or len({r['seller'] for r in seeds}) != len(seeds):
        raise ValueError('卖家入口无效')
    seen = {c['item_id'] for c in home}
    for seed in seeds:
        for card in await linked_cards(open_page, seed):
            if card['item_id'] in seen:
                continue
            home.append(dict(card, lead=seed['seller']))
            seen.add(card['item_id'])


async def read(job):
    if job.get('mode') not in ('item', 'detail_batch','recommendations'):
        raise ValueError('仅支持商品详情')
    job.pop('_storage_state', None)
    saved_state = scoped_storage_state(job.pop('storage_state', None))
    complete = True
    parts = [part.strip().partition("=") for part in job.pop("cookie").split(";")]
    cookies = [dict(name=name, value=value, domain=".goofish.com", path="/", secure=True)
               for name, equals, value in parts if equals and name]
    async with async_playwright() as playwright:
        bins = list(Path("playwright-runtime/amd64/playwright-browsers").glob("chromium-*/**/chrome"))
        if len(bins) != 1:
            raise RuntimeError("缺少有界面 Chromium")
        browser = await playwright.chromium.launch(executable_path=str(bins[0].resolve()), headless=False)
        try:
            context = await browser.new_context(storage_state=saved_state) if saved_state else await browser.new_context()
            if not saved_state:
                await context.add_cookies(cookies)

            @asynccontextmanager
            async def goofish_page():
                nonlocal complete
                page = await context.new_page()
                page.set_default_navigation_timeout(18000)
                try:
                    yield page
                finally:
                    primary = sys.exc_info()[1]
                    if primary:
                        complete = False
                    try:
                        try:
                            text = await page.locator("body").inner_text(timeout=1500)
                        except BrowserTimeout:
                            text = ""
                        if not (primary and stop_code(primary)):
                            if any('/_____tmd_____' in urlsplit(f.url).path for f in page.frames):
                                raise PlatformStop('VERIFY_REQUIRED')
                            if DENIED.search(text):
                                raise PlatformStop('UNCONFIRMED')
                    finally:
                        await page.close()

            # 保留 CLI 的正常读取与停止行为，仅在归一化时利用同一商品响应补齐缺项。
            original_result=view._view_result
            def with_metrics(raw,item_id):
                return fill_detail_metrics(original_result(raw,item_id),raw,item_id)
            view._view_result=with_metrics
            view.goofish_page = goofish_page
            if job["mode"] == 'recommendations':
                # 先读取首页首屏，再按任务指定的卖家和主题增补去重后的商品。
                async with goofish_page() as page:
                    response=await page.goto('https://www.goofish.com/',wait_until='domcontentloaded')
                    if response and response.status in (401,403,429):
                        raise PlatformStop({401:'LOGIN_REQUIRED',403:'PLATFORM_ACCESS_DENIED',429:'RATE_LIMITED'}[response.status])
                    links=page.locator('a[href*="/item?"],a[href^="item?"]')
                    try:
                        await links.first.wait_for(state='attached',timeout=12000)
                    except BrowserTimeout:
                        if '/login' in urlsplit(page.url).path:
                            raise PlatformStop('LOGIN_REQUIRED')
                    raw=await links.evaluate_all("""nodes => nodes.map(a=>({url:a.href,text:a.innerText,
                        alt:a.querySelector('img')?.alt||''}))""")
                    result = dict(rows=cards_from_links(raw),stopped=None)
                if job.get('explore'):
                    await expand_cards(goofish_page, home=result['rows'], explore=job['explore'])
                if job.get('queries'):
                    await query_cards(goofish_page, queries=job['queries'], home=result['rows'])
            elif job["mode"] == 'detail_batch':
                result = await read_batch(job)
                complete = complete and not result['stopped'] and len(result['rows']) == len(job['ids'])
            else:
                result = await view._run(job["item"])
            if complete and result is not None:
                try:
                    state = scoped_storage_state(await context.storage_state(indexed_db=True))
                    if state is not None:
                        job['_storage_state'] = state
                except Exception:
                    # 状态导出失败不影响已成功读取的商品，也不覆盖上次会话。
                    pass
            return result
        finally:
            if 'original_result' in locals():
                view._view_result=original_result
            await browser.close()


def main():
    if not os.environ.get("DISPLAY"):
        # 单实例锁位于选品服务目录，任务缓存位于本次 systemd 实例独享的临时目录。
        lock = open('/run/ydisks-selection/browser.lock', 'a')
        fcntl.flock(lock, fcntl.LOCK_EX)
        os.set_inheritable(lock.fileno(), True)
        available = next(int(s.split()[1]) for s in Path('/proc/meminfo').read_text().splitlines() if s.startswith('MemAvailable:'))
        if available < 768 * 1024:
            print(json.dumps({'error':'LOW_MEMORY'}))
            return 1
        os.environ.update(HOME='/var/tmp', TMPDIR='/var/tmp', XDG_CACHE_HOME='/var/tmp/cache', XDG_CONFIG_HOME='/var/tmp/config')
        os.execv('/usr/bin/xvfb-run', ['xvfb-run','-a','-s','-screen 0 1024x768x24 -nolisten tcp',sys.executable,'-I','-B',__file__])
    job = json.load(sys.stdin)
    try:
        result = asyncio.run(read(job))
    except PlatformStop as exc:
        error = exc.code
    except BrowserTimeout:
        error = "TIMEOUT"
    except GoofishError as exc:
        error = stop_code(exc) or 'page_response'
    except Exception:
        error = "reader"
    else:
        print(json.dumps({"account": job["account"], "payload": result, "_storage_state": job.pop("_storage_state", None)}, ensure_ascii=False))
        return 0
    print(json.dumps({"error": error}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
