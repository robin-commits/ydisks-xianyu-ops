"""使用 goofish-cli 的商品详情命令。会话仅用于本次普通浏览器上下文。"""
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
from market import product, PlatformStop
from sample_board import cards_from_links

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
            await asyncio.sleep(5)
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


async def read(job):
    if job.get('mode') not in ('item', 'detail_batch','recommendations'):
        raise ValueError('仅支持商品详情')
    parts = [part.strip().partition("=") for part in job.pop("cookie").split(";")]
    cookies = [dict(name=name, value=value, domain=".goofish.com", path="/", secure=True)
               for name, equals, value in parts if equals and name]
    async with async_playwright() as playwright:
        bins = list(Path("playwright-runtime/amd64/playwright-browsers").glob("chromium-*/**/chrome"))
        if len(bins) != 1:
            raise RuntimeError("缺少有界面 Chromium")
        browser = await playwright.chromium.launch(executable_path=str(bins[0].resolve()), headless=False)
        try:
            context = await browser.new_context()
            await context.add_cookies(cookies)

            @asynccontextmanager
            async def goofish_page():
                page = await context.new_page()
                page.set_default_navigation_timeout(18000)
                try:
                    yield page
                finally:
                    primary = sys.exc_info()[1]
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

            view.goofish_page = goofish_page
            if job["mode"] == 'recommendations':
                # 仅读取首页已渲染的商品链接，不翻页、不触发关键词搜索。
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
                    return dict(rows=cards_from_links(raw),stopped=None)
            if job["mode"] == 'detail_batch':
                return await read_batch(job)
            return await view._run(job["item"])
        finally:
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
        print(json.dumps({"account": job["account"], "payload": result}, ensure_ascii=False))
        return 0
    print(json.dumps({"error": error}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
