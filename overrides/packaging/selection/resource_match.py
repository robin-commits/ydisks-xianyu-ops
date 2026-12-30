"""采集按资源去重。只比较同一用户的数据，不合并不同链接的热度。"""
import json
import re
import unicodedata

MIN_TITLE = 8
PROMO = re.compile(
    r'限时(?:特惠|优惠|特价|秒杀)|超便宜|拍下(?:自动)?秒发|自动发货|极速发货|秒拍秒发|秒发|'
    r'百度(?:网盘|云盘|云)(?:链接|分享|发货|直发|发送)?|包邮|特价秒杀')
# 保留版本号的小数点和不同平台、年级、上下册等限定。标题相似不能覆盖规格差异。
VARIANT = re.compile(
    r'\d+|[a-z]+|安卓|苹果|'
    r'[一二三四五六七八九十]+(?:年级|册|级|卷)|[上下](?:册|卷|篇|学期)|'
    r'初级|中级|高级|基础版|专业版|旗舰版|中文版|英文版|国考|省考|语文|数学|英语|物理|化学|历史|地理|生物')


def normalize(raw):
    text = unicodedata.normalize('NFKC', raw or '').casefold()
    text = PROMO.sub('', re.sub(r'\s+', '', text))
    text = text.replace('c++', 'cplusplus').replace('c#', 'csharp')
    return re.sub(r'[\W_]', '', re.sub(r'(?<=\d)\.(?=\d)', '点', text))


def title_key(item, *, detailed=False):
    """短泛词、截断卡片允许继续读取详情。"""
    raw = (item.get('title') or '').strip()
    if '…' in raw or '...' in raw:
        return ''
    # 部分卡片把实时想要人数插在标题与价格之间。
    raw = re.sub(r'(?<![\d.])\d+(?:\.\d+)?\s*[千万]?\+?\s*人想要', '', raw)
    title = normalize(raw)
    if len(title) < (5 if detailed else MIN_TITLE) or len(set(title)) < 5 or len(re.sub(r'\d', '', title)) < 4:
        return ''
    return title


# 同款发布状态单独核验。只忽略明确的促销和发货措辞，不放宽采集去重。
LISTING_BOILERPLATE = re.compile(r'大优惠|(?:(?:夸克|百度|夸|度)(?:网|云)?盘){1,2}发货')


def publication_key(title, description):
    """完整标题和足够长的正文必须同时相同，不能只凭同名、主题或热度推断。"""
    key = title_key({'title': LISTING_BOILERPLATE.sub('', title or '')})
    if not key or not description:
        return None
    detail = normalize(LISTING_BOILERPLATE.sub('', description)).removeprefix(key)
    if len(detail) < 60:
        return None
    return key, detail


def grams(text, size):
    return {text[i:i+size] for i in range(len(text)-size+1)}


def overlap(a, b):
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0


class ResourceIndex:
    """同名资源直接命中。改名还需要足够长、内容高度重合的详情。"""

    def __init__(self):
        self.titles = {}
        self.variants = {}

    def add(self, item, *, titles_only=False):
        title = title_key(item, detailed=True)
        if not title:
            return
        if len(title) >= MIN_TITLE:
            self.titles.setdefault(title, item['item_id'])
        if titles_only:
            return
        desc = normalize((item.get('description') or '')[:2000])
        if len(desc) >= 36:
            specs = tuple(VARIANT.findall(title))
            self.variants.setdefault(specs, []).append((grams(title, 2), desc, item['item_id']))

    def match(self, item):
        title = title_key(item, detailed=True)
        if not title:
            return None
        if title in self.titles:
            return self.titles[title]
        desc = normalize((item.get('description') or '')[:2000])
        if len(desc) < 36:
            return None
        words, content = grams(title, 2), grams(desc, 3)
        for old_words, old_content, key in self.variants.get(tuple(VARIANT.findall(title)), ()):
            # 短标题必须有一致的标题片段和高度一致的长描述才能判重。
            threshold = 1 if min(len(words), len(old_words)) < MIN_TITLE - 1 else .72
            if overlap(words, old_words) >= threshold and overlap(content, grams(old_content, 3)) >= .88:
                return key
        return None


def inventory(conn, uid, *, archives_only=False, titles_only=False):
    """以历史、导入和上一轮为基准。升级时将当前轮单独按热度重放。"""
    index = ResourceIndex()
    for key, body in conn.execute("""SELECT h.item,coalesce(p.body,h.body) FROM collection_history h
            LEFT JOIN products p USING(uid,item) WHERE h.uid=?1 AND (?2=0 OR h.current=0)
            UNION ALL SELECT item,body FROM products WHERE uid=?1 AND imported=1""", (uid, archives_only)):
        index.add(dict(json.loads(body), item_id=key), titles_only=titles_only)
    return index
