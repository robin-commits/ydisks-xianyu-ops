"""选品策略、商品详情和闲鱼分享链接。"""
import hashlib
import json
import re
import socket
from itertools import zip_longest
from decimal import Decimal, InvalidOperation
from urllib import request, parse, error


LEGACY_TOPICS = {
    '设计素材': '原创素材包', '学习资料': '主题班会PPT 课件',
    '数码模板': '电子手账模板', '手工图纸': '拼豆图纸',
    '摄影后期': '剪映 素材 调色预设', '生活指南': '空气炸锅 食谱 PDF',
    '音乐与音效': '钢琴简谱 PDF', '游戏素材': '模拟人生4 建筑存档',
}
CATEGORIES = {
    '软件工具': '批量重命名 工具 安装包', 'AI 素材': 'ComfyUI 工作流 JSON',
    '电子书': '电子书 EPUB', '跨领域探索': '可下载 源文件',
    **LEGACY_TOPICS,
}
DEFAULT = dict(category=next(iter(CATEGORIES)), topics=list(CATEGORIES), keyword='', minimum='0', maximum='5', sort='want_count',
               weekdays=[], at='09:00')
HEAT_METRICS = ('want_count', 'collect_count', 'browse_count')
ITEM = re.compile(r'[0-9]{6,24}')
HOSTS = {'www.goofish.com','goofish.com','h5.m.goofish.com','m.goofish.com',
         'm.tb.cn','e.tb.cn','h5.m.taobao.com','market.m.taobao.com','pages.goofish.com'}

def money(value):
    try:
        result=Decimal(str(value).lstrip('¥￥').strip())
    except (InvalidOperation, ValueError):
        raise ValueError('价格格式无效') from None
    if not result.is_finite() or not 0 <= result <= 99999999:
        raise ValueError('价格超出范围')
    return result

def strategy(raw):
    data={key:raw.get(key, default) for key,default in DEFAULT.items()}
    if not isinstance(data['keyword'],str) or len(data['keyword'])>80:
        raise ValueError('关键词最多 80 字')
    topics = raw.get('topics', [raw['category']] if 'category' in raw else list(CATEGORIES))
    if not isinstance(topics, list) or any(not isinstance(t, str) or t not in CATEGORIES for t in topics):
        raise ValueError('请至少选择一个有效资源主题')
    if not topics:
        if not data['keyword'].strip():
            raise ValueError('请至少选择一个有效资源主题')
        topics = list(CATEGORIES)
    data['topics'] = [topic for topic in CATEGORIES if topic in topics]
    data['category'] = data['topics'][0]
    if data['sort'] not in HEAT_METRICS:
        raise ValueError('请选择有效分类和热度排序')
    for field in ('minimum','maximum'):
        if data[field]!='': data[field]=str(money(data[field]))
    if all(data[k]!='' for k in ('minimum','maximum')) and money(data['minimum'])>money(data['maximum']):
        raise ValueError('最低价高于最高价')
    if not isinstance(data['weekdays'],list) or any(type(d) is not int or not 0<=d<=6 for d in data['weekdays']):
        raise ValueError('星期无效')
    if not isinstance(data['at'],str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',data['at']):
        raise ValueError('时间无效')
    return data

def safe_url(url):
    u=parse.urlsplit(url)
    if u.scheme!='https' or u.hostname not in HOSTS or u.username or u.password or u.port not in (None,443):
        raise ValueError('请粘贴闲鱼商品分享链接')
    return u

def direct_id(url):
    u=safe_url(url)
    if u.hostname in ('m.tb.cn','e.tb.cn'): return ''
    if 'item' not in u.path.lower() and 'detail' not in u.path.lower(): return ''
    q=parse.parse_qs(u.query)
    for k in ('itemId','item_id','id'):
        value=q.get(k,[''])[0]
        if ITEM.fullmatch(value): return value
    return ''

class SafeRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        safe_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def resolve(text):
    match=re.search(r'https://[a-zA-Z0-9./?&%#_~+=:-]+',text)
    if not match: raise ValueError('没有找到闲鱼分享链接')
    url=match.group().rstrip('.,')
    item=direct_id(url)
    if item: return item
    opener=request.build_opener(SafeRedirect())
    with opener.open(request.Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=8) as response:
        item=direct_id(response.geturl())
        if item:return item
        html=response.read(256000).decode('utf-8','replace').replace('\\/','/').replace('&amp;','&')
    ids=set()
    for link in re.findall(r'https://(?:www\.goofish\.com/item|h5\.m\.goofish\.com/item)[^\s"\'<>\\]+',html):
        value=direct_id(link)
        if value:ids.add(value)
    if len(ids)==1: return ids.pop()
    raise ValueError('这个分享页没有给出唯一商品，粘贴闲鱼商品详情链接可重新导入')

class BatchTimeout(ValueError):
    """本批次超过读取期限，其他批次仍可继续。"""

STOP_REASONS = {
    'PLATFORM_ACCESS_DENIED':'闲鱼拒绝访问',
    'VERIFY_REQUIRED':'闲鱼要求安全验证',
    'RATE_LIMITED':'闲鱼明确限制了请求频率',
    'LOGIN_REQUIRED':'闲鱼要求登录或会话已过期',
    'UNCONFIRMED':'页面有异常提示，具体原因未确认',
}

class PlatformStop(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(STOP_REASONS[code])

def read_platform(uid,**job):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.settimeout(485)
        channel.connect('/run/ydisks-selection-browser.sock')
        channel.sendall(json.dumps(dict(job, owner=str(uid))).encode())
        channel.shutdown(socket.SHUT_WR)
        with channel.makefile('rb') as response:
            try:
                data = json.load(response)
            except TimeoutError as exc:
                raise BatchTimeout('当前读取批次等待超时') from exc
            except (ValueError, ConnectionError) as exc:
                raise ValueError('当前读取批次意外退出，未返回有效结果') from exc
    if 'error' in data:
        code = data['error']
        if code in STOP_REASONS:
            raise PlatformStop(code)
        if code == 'BATCH_TIMEOUT':
            raise BatchTimeout('当前读取批次已到运行时限')
        names={'ACCOUNT_CHANGED':'检索账号排序已变更，请重新选品','LOW_MEMORY':'可用内存低于 768 MiB，本次暂缓打开选品浏览器','TIMEOUT':'闲鱼页面加载超时','LOGIN_REQUIRED':'闲鱼要求验证检索账号的登录状态','PLATFORM_ACCESS_DENIED':'闲鱼已限制此云端浏览器的访问，未取得商品数据','browser':'云端浏览器启动失败','reader':'云端读取器未启动','session':'账号会话未能加载','decode':'闲鱼响应格式异常','page_response':'闲鱼网页未返回本次查询的商品数据'}
        if not re.fullmatch(r'[A-Z_0-9]{2,65}',code) and code not in names and code not in ('用户不可用','没有可用账号','账号会话不可用','账号排序无效'):
            code='reader'
        raise ValueError(names.get(code,'闲鱼读取失败：'+code))
    return data['account'],data['payload']

def count(value):
    """只接收详情中可核实的非负整数，保留缺失值。"""
    value = str(value).strip()
    if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
        return int(value.replace(",", ""))
    return None


def product(detail, item_id):
    seller = str(detail.get('seller_id') or '')
    if str(detail.get('item_id')) != item_id or not seller.isdigit() or not detail.get('title'):
        raise ValueError('商品或卖家 ID 无法核实')
    images = []
    for link in detail.get('image_urls', []):
        u = parse.urlsplit(link)
        if u.scheme in ('http', 'https') and (u.hostname or '').endswith('.alicdn.com') and not u.username and not u.password:
            images.append(parse.urlunsplit(u._replace(scheme='https')))
    return dict(item_id=item_id, title=detail['title'], description=detail.get('description') or '',
                price=str(money(detail.get('price'))), category=detail.get('category'), seller=detail.get('seller_name'),
                seller_id=seller, status=detail.get('status'), price_kind=detail.get('price_kind'),
                url='https://www.goofish.com/item?id='+item_id, seller_url='https://www.goofish.com/personal?userId='+seller,
                images=images[:9], **{metric: count(detail.get(metric)) for metric in HEAT_METRICS})


def within_price(item, options):
    try:
        price = money(item.get('price'))
    except ValueError:
        return False
    return ((not options['minimum'] or price >= money(options['minimum']))
            and (not options['maximum'] or price <= money(options['maximum'])))


def card_wants(card):
    for label in card.get('labels', []):
        if label.get('group') == 'r3' and (match := re.fullmatch(r'([0-9,]+)人想要', label.get('text', '').strip())):
            value = count(match[1])
            if value is not None:
                return value
    return -1


def card_signature(card):
    # 标题字段含搜索卡片所展示的描述；价格、卖家或文字改变即重新打开详情。
    fields = [card.get(key) for key in ('item_id', 'title', 'price', 'seller_nick')]
    if not all(isinstance(value, str) and value.strip() for value in fields):
        return None
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def recently_checked(card, previous, now):
    when = previous.get('detail_checked_at', 0)
    if type(when) is not int or not (0 < when <= now < when + 1800):
        return None
    signature = card.get('card_signature') or card_signature(card)
    wants = card_wants(card)
    if signature and previous.get('card_signature'):
        if signature != previous['card_signature']:
            return None
    elif not previous.get('title') or not str(card.get('title','')).startswith(previous['title']):
        return None
    if not within_price(previous, {'minimum':card['price'], 'maximum':card['price']}):
        return None
    use_card_count = wants >= 0 and card.get('observed_at',now) >= when
    return dict(previous, want_count=wants if use_card_count else previous.get('want_count'), detail_reused=True)


def matching_cards(page, options):
    if page.get('result_kind') not in ('search', 'empty', 'related_search'):
        raise ValueError('无法确认闲鱼搜索结果结构')
    if page['result_kind'] != 'search':
        return []
    # 关键词搜索保留网页原序，供用户对照。自动发现仍在读取进程内过滤价格。
    fields = ('item_id', 'price', 'title', 'seller_nick', 'labels')
    return [{key: card[key] for key in fields if key in card}
            for card in page['items']
            if ITEM.fullmatch(str(card.get('item_id', ''))) and (options.get('keyword','').strip() or within_price(card, options))]


def search_wants(card):
    value = card_wants(card)
    if value >= 0:
        return value
    # 仅用于初选，例如“1.2万人想要”按页面展示的量级比较；详情仍核验真实计数。
    for label in card.get('labels', []):
        if label.get('group') == 'r3':
            match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(万|千)?\+?\s*人想要', label.get('text', '').strip())
            if match:
                return int(Decimal(match[1]) * {'万':10000, '千':1000, None:1}[match[2]])
    return -1


def select_candidates(groups, metric):
    if metric == 'want_count':
        # 全部主题共享候选池。同一商品多次出现时优先使用最近一次带明确人数的观察。
        unique = {}
        for group in groups:
            for card in group:
                item_id = card['item_id']
                if item_id not in unique or search_wants(card) >= 0:
                    unique[item_id] = card
        return sorted(unique.values(), key=lambda card: (-search_wants(card), card['item_id']))[:20]
    # 收藏与浏览由详情提供，沿用这两种策略的跨主题取样方式。
    unique = {}
    per_theme = []
    for group in groups:
        ids = list(dict.fromkeys(card['item_id'] for card in group))[:10]
        per_theme.append(ids)
        unique.update((card['item_id'],card) for card in group)
    ids = dict.fromkeys(i for row in zip_longest(*per_theme) for i in row if i)
    return [unique[i] for i in list(ids)[:20]]


# 卖家明确提及文件、文件格式或网盘交付时才纳入候选。
CLOUD_DELIVERY = re.compile(r"(?:网盘|云盘)(?:链接|分享|发货|交付|下载)?|度盘\s*(?:链接|分享|发货|交付|下载|秒发)|(?:百度|夸克).{0,12}(?:自动发货|链接|秒发)")
FILE_OFFER = re.compile(r"电子(?:书|图纸|手[帐账]|模板|文档|文件|请柬)|源文件|压缩包|字体文件|存档文件|音频文件|视频文件|提示词文件|模型文件|工作流文件|插件包|安装包|"
                        r"(?:pdf|pptx?|psd|svg|epub|mobi|azw3|safetensors|gguf|3mf|dxf|xlsx?|docx?|stl|mp[34]|wav|png|jpe?g|zip|rar|abr|xmp|cube|ttf|otf)(?![a-z])", re.I)
PHYSICAL = re.compile(r"包邮|到付|快递(?:寄|发|包邮)|纸质(?:书|版|教材)|实物(?:书|发货|商品|寄出)|材料包|代做|代画|代练|上门服务|一对一(?:定制|辅导)")
NEGATED_PHYSICAL = re.compile(r"(?:无需|不是|没有|无|非|不含|不发|不寄)(?:任何)?(?:实物(?:发货|商品)?|快递|纸质(?:书|版|教材)?|材料包)")
SERVICE_OFFER = re.compile(r"账号(?:出租|租赁|合租|共享|直充)|(?:会员|话费|游戏币)充值|(?:激活|兑换|卡密)(?:码|密钥)?(?:发货|直发)|"
                           r"仅限在线|仅(?:在线|网页)观看|不可下载|不(?:支持|提供)下载|(?:会员|软件)代充|远程安装服务")
SERVICE_TITLE = re.compile(r"激活码|兑换码|卡密|会员(?:账号|帐号|直充)|代充|(?:网盘|云盘)(?:会员|扩容|年卡|账号|帐号|代下)|播放器|硬盘盒|二手.{0,8}(?:平板|手机|ipad)|打印机|装订本|实体书|散珠|成品摆件", re.I)
GAME_SERVICE = re.compile(r"(?:实体卡|数字版|游戏本体|扫码)\s*代领|代领取.{0,8}(?:费用|服务)|(?:游戏机|主机)免押出租")


def file_evidence(detail):
    title = NEGATED_PHYSICAL.sub('', str(detail.get('title') or ''))
    text = NEGATED_PHYSICAL.sub('', title + ' ' + str(detail.get('description') or ''))
    main_offer = re.split(r'附赠|随单赠|随书附|附送|赠送', text, maxsplit=1)[0]
    if PHYSICAL.search(text) or SERVICE_OFFER.search(text) or SERVICE_TITLE.search(title) or GAME_SERVICE.search(title):
        return None
    # 否定网盘交付的措辞不能作为肯定证据，仍可依明确的文件格式入选。
    main_offer = re.sub(r'(?:无|非|不用|没有|不发|不提供|无需)[^，。！、\s]{0,3}(?:网盘|云盘|度盘)(?:链接|分享|发货|交付|下载|秒发)?', '', main_offer)
    match = CLOUD_DELIVERY.search(main_offer) or FILE_OFFER.search(main_offer)
    return match[0] if match else None


def rank(details, options):
    metric = options['sort']
    keys = [metric, *(key for key in HEAT_METRICS if key != metric)]
    eligible = [d for d in details if file_evidence(d) and within_price(d, options) and any(d.get(k) is not None for k in keys)
                and d.get('status') in ('在线', '在售') and d.get('price_kind') == 'fixed']
    return sorted(eligible, key=lambda d: (*[-(d[k] if d.get(k) is not None else -1) for k in keys], d['item_id']))
