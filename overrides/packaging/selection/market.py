"""选品策略、商品详情和闲鱼分享链接。"""
import json
import re
import socket
from decimal import Decimal, InvalidOperation
from urllib import request, parse, error


DEFAULT = dict(minimum='0.5', maximum='5', sort='want_count', weekdays=[], at='09:00')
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
    if data['sort'] not in HEAT_METRICS:
        raise ValueError('请选择有效热度排序')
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
        names={'ACCOUNT_CHANGED':'采集任务账号不一致，请重新提交','ACCOUNT_UNAVAILABLE':'所选账号已删除或不属于当前用户，请重新选择','LOW_MEMORY':'可用内存低于 768 MiB，本次暂缓打开选品浏览器','TIMEOUT':'闲鱼页面加载超时','LOGIN_REQUIRED':'闲鱼要求验证检索账号的登录状态','PLATFORM_ACCESS_DENIED':'闲鱼已限制此云端浏览器的访问，未取得商品数据','browser':'云端浏览器启动失败','reader':'云端读取器未启动','session':'账号会话未能加载','decode':'闲鱼响应格式异常','page_response':'闲鱼网页未返回本次查询的商品数据'}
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


def fill_detail_metrics(detail, raw, item_id):
    """从同一详情响应的具名商品属性补取精确指标，只信任当前商品。"""
    item=(raw.get('data') or {}).get('itemDO') or {}
    if str(item.get('itemId'))!=str(item_id):
        return detail
    names={'想要人数':'want_count','想要数':'want_count','收藏人数':'collect_count','收藏数':'collect_count',
           '浏览量':'browse_count','浏览次数':'browse_count'}
    candidates={key:set() for key in HEAT_METRICS}
    for label in item.get('itemLabelExtList') or []:
        if isinstance(label,dict) and (key:=names.get(label.get('propertyText'))):
            value=count(label.get('text'))
            if value is not None:
                candidates[key].add(value)
    for key,values in candidates.items():
        if count(detail.get(key)) is None and len(values)==1:
            detail[key]=values.pop()
    return detail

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


# 自动发现、商品库和推荐共用同一证据门槛。网盘名称不能代替文件或交付方式。
BAIDU = r'(?:百度网盘|百度云盘|百度云|度盘)'
DELIVERY = re.compile(BAIDU+r'(?:直接|自动|永久|分享|在线|进行|方式|极速|一键|自助|发送|资源|文件|的){0,2}(?:发货|交付|秒发|链接|下载|分享|提取码|发送|传输|自取|领取)|'
    r'(?:交付方式|发货方式|发送方式|交付渠道|发货渠道|发货|交付|发至|发到|发送至|发送到|秒发)[：:为用是通过]*'+BAIDU)
DIGITAL = re.compile(r'电子版|电子档|电子资料|虚拟(?:商品|产品|资料|资源)|数字(?:商品|产品|文件|资源|下载)|非实物|无实物|不发实物|'
    r'图纸|源文件|模型文件|文档|素材|表格|资料包|压缩包|模板|课件|录播课|视频教程|教程视频|电子教材|脚本文件|工作流|预设|曲谱|软件包|纸样|字库|音效|壁纸|字体包|插件|安装程序')
EXCLUDED = re.compile(r'网盘(?:会员|扩容|年卡|账号|帐号|代下|发货教[程学])|代(?:充|下|存|传|操作|找|剪辑|设计|制作|安装|打印|写)|'
    r'账号(?:出售|共享|合租|出租)|(?:出售|租赁|共享)(?:账号|帐号)|卡密|兑换码|激活码|会员(?:直充|充值|年卡|月卡)|远程(?:操作|安装|协助)|'
    r'实物|邮寄|发快递|纸质|印刷版|成品发货|打印版|装订版|实体书|实体版')
DENIED_DELIVERY = re.compile(r'(?:不支持|不提供|不用|没有|不含|不发|不走|不通过|无需|无|非|不是|请勿|无法|不使用|不接受|不再|不带|仅限夸克|只发夸克|不)[^，。；!！,;]{0,8}'+BAIDU+
    '|'+BAIDU+r'[^，。；!！,;]{0,8}(?:不发|不可|不支持|失效|无法|取消|已过期|不提供|不能|不可用)|(?:只发|仅发|仅限|只支持|仅支持)(?:夸克|阿里|天翼|迅雷|移动|123云)')

def cloud_delivery_evidence(detail):
    import unicodedata
    text = '。'.join(str(detail.get(key) or '') for key in ('title','description'))
    text = re.sub(r'[ \t\u200b\u3000]+','',unicodedata.normalize('NFKC',text))
    offer = re.split(r'附赠|随单赠|随书附|附送|赠送|另赠|加赠',text,maxsplit=1)[0]
    clean = NEGATED_PHYSICAL.sub('',offer)
    if (not (DIGITAL.search(offer) or FILE_OFFER.search(offer)) or EXCLUDED.search(clean)
            or PHYSICAL.search(clean) or SERVICE_OFFER.search(clean) or GAME_SERVICE.search(clean)
            or SERVICE_TITLE.search(clean.split('。',1)[0])):
        return None
    offer = re.sub(r'[,，](?=(?:链接)?(?:已失效|不可用|不支持|不发货|已过期))','',clean)
    if DENIED_DELIVERY.search(offer):
        return None
    match = DELIVERY.search(offer)
    return match[0] if match else None


def rank(details, options):
    metric = options['sort']
    keys = [metric, *(key for key in HEAT_METRICS if key != metric)]
    eligible = [d for d in details if cloud_delivery_evidence(d) and within_price(d, options) and any(d.get(k) is not None for k in keys)
                and d.get('status') in ('在线', '在售') and d.get('price_kind') == 'fixed']
    return sorted(eligible, key=lambda d: (*[-(d[k] if d.get(k) is not None else -1) for k in keys], d['item_id']))
