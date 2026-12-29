"""后台选品。按用途观察独立卖家，不把不同商品的累计想要当作增长。"""
import json
import math
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import groupby

import directions
import heat_history as heat
import sample_board
import today
from market import ITEM, money

DAY = heat.DAY
# 对照池只保存榜单去重掉的合格样本。两周滚动保留，不进入历史、导入、发布。
SCHEMA = """
CREATE TABLE IF NOT EXISTS selection_ranked(
 uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS selection_results(
 uid INTEGER PRIMARY KEY,at INTEGER NOT NULL,summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS selection_peer(
 uid INTEGER NOT NULL,item TEXT NOT NULL,seller TEXT NOT NULL,topic TEXT NOT NULL,
 at INTEGER NOT NULL,wants INTEGER NOT NULL,price TEXT NOT NULL,PRIMARY KEY(uid,item,at));
CREATE TABLE IF NOT EXISTS selection_queries(
 uid INTEGER NOT NULL,term TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(uid,term));
"""
# 先分辨具体用途，再做通用提取。相邻用途只拓展检索，不并入同一组统计。
ALIASES = (
    (r'小学生?.{0,4}科普(?:知识)?(?:ppt|课件)', '小学生科普课件'),
    (r'短视频.{0,5}零食素材|零食.{0,6}(?:带货|视频)素材', '零食带货视频素材'),
    (r'指弹吉他谱|吉他指弹谱|指弹曲谱', '指弹吉他谱'),
    (r'游戏.{0,3}音效(?:库|素材|合集)?', '游戏音效'),
    (r'考研英语.{0,4}阅读', '考研英语阅读'),
    (r'读书分享.{0,4}(?:ppt|课件)', '读书分享PPT'),
    (r'钩针.{0,4}编织图解|钩针图解', '钩针编织图解'),
    (r'水饺.{0,6}配方', '水饺配方'),
    (r'县域.*(?:面板|指标)|区县.*面板', '区县面板数据'),
    (r'县域统计年鉴', '县域统计年鉴'),
    (r'人口(?:和|与)?就业统计年鉴', '人口就业统计年鉴'),
    (r'(?:前沿部署工程师|\bfde\b|fde工程师)', 'FDE工程师'),
    (r'一人公司|独立创业|opc实战|\bopc\b', '一人公司'),
    (r'work\s*buddy', 'WorkBuddy'),
    (r'(?:个人|求职|应届生)?简历(?:word|ppt)?模板', '简历模板'),
)
ADJACENT = {
    '一人公司': ('一人公司报价单模板','一人公司获客实战','AI员工搭建教程','一人公司记账表格','AI办公自动化工作流'),
    'FDE工程师': ('前沿部署工程师面试资料','AI项目交付清单','智能体部署教程'),
    'WorkBuddy': ('WorkBuddy办公工作流','AI文档自动化模板'),
    '区县面板数据': ('区县经济指标Excel','县域统计年鉴'),
    '简历模板': ('求职进度表模板','应届生面试清单'),
}
LABEL = re.compile(r'[a-zA-Z0-9一-鿿]{4,22}')
UNSAFE = re.compile(r'\d{5}|微信|联系|私信|账号|密码|提取码|链接|http|www|电话|旺旺|加群|QQ|VX|出售|包邮|代购|激活码|卡密',re.I)
CUT = re.compile(r'百度网盘|自动发货|秒发|度盘|网盘发货|电子版|全套|精选|高清|最新|更新|原创|整理|合集|【|】|\d{4}年?|\d+套',re.I)


def topic(title):
    text = unicodedata.normalize('NFKC', title or '')[:128]
    if re.search(r'\d{7}|微信|提取码|https?://|www\.',text,re.I):
        return ''
    text = ' '.join(CUT.sub(' ', text).split())
    text = re.sub(r'^(?:年|标题|新款|出一套|[\d一二三四五六七八九十百千万]+[套本份款张个首节页]+)\s*', '', text)
    if UNSAFE.search(text):
        return ''
    for pattern, label in ALIASES:
        if re.search(pattern, text, re.I):
            return label
    # 按具体主题区分行业和学科，不把“统计年鉴”“电子资料”等泛称视作同款。
    match = re.search(r'([一-鿿]{2,12}(?:年鉴|年报|发展报告|研究报告|分析报告|趋势报告|产业报告|行业报告|调研报告|研究白皮书|统计资料汇编))', text)
    label = match[1].removeprefix('中国') if match else directions.purpose(text)
    if not label:
        match = re.search(r'([a-zA-Z一-鿿]{2,12}(?:技术配方|备考资料|面板数据|行业报告|操作手册|学习资料|语料库|面试题|题库|实战指南|操作教程|数据集|真题|参数表|合唱谱|伴奏曲|视频教程|摄影教程|分镜脚本|教案|录播课|乐谱|剪辑素材))', text)
        label = match[1] if match else ''
    label = re.sub(r'\s+', '', label).removesuffix('pdf')
    if re.search(r'^(?:[一二三四五六七八九十百千万\d]+本)?套装|^套大全集|^三本|^\d|^款|^年|丨|安装包$|^mac版|^win版',label,re.I):
        return ''
    if not LABEL.fullmatch(label) or UNSAFE.search(label) or directions.GENERIC.fullmatch(label):
        return ''
    if label in ('统计年鉴','学习资料','网盘资料','电子文档','图书套装','虚拟商品','资料合集','行业报告'):
        return ''
    return label


def variants(label):
    if label in ADJACENT:
        return ADJACENT[label]
    # 从实际标题派生新意图，未见过的主题也能产生候选。
    for end, alternatives in [('发展报告',('研究报告','统计数据')),('统计年鉴',('面板数据','指标Excel')),('年鉴',('年度数据','统计表格')),('模板',('素材包','可编辑模板')),
                              ('资料',('题库','知识清单')),('图解',('图纸','教程')),
                              ('工作流',('实战教程','模板')),('行业报告',('研究报告','数据集'))]:
        if label.endswith(end) and len(label)>len(end)+1:
            return tuple(label[:-len(end)]+suffix for suffix in alternatives)
    return (label+'教程',label+'资料包')


@dataclass
class Shop:
    sellers: set = field(default_factory=set)
    items: set = field(default_factory=set)
    paid: Counter = field(default_factory=Counter)
    tested: Counter = field(default_factory=Counter)
    sold: Counter = field(default_factory=Counter)

    def owns(self, row):
        return str(row.get('seller_id')) in self.sellers or row['item_id'] in self.items

    def evidence(self, label):
        if not label:
            return 0
        # 少量试卖结果向中性收缩，同一链接热销不能等价于多款可卖。
        n, wins = self.tested[label], self.sold[label]
        return min(1, (min(self.paid[label], 6)/6 + 2*wins)/(n+1))


def shop(database, uid, now):
    """从主库只读汇总同一用户近三十天的净付款，包含非选品页发布的商品。"""
    result = Shop()
    try:
        with closing(sqlite3.connect(database, uri=True, timeout=2)) as main:
            main.execute('PRAGMA query_only=ON')
            main.execute('BEGIN')
            result.sellers = {str(a) for a, in main.execute('SELECT id FROM cookies WHERE user_id=?',(uid,))}
            rows = main.execute("""SELECT i.cookie_id,i.item_id,i.item_title,
                    cast(strftime('%s',i.created_at) as integer),i.deleted_at,i.platform_off_shelf
                FROM item_info i JOIN cookies c ON c.id=i.cookie_id WHERE c.user_id=?""", (uid,)).fetchall()
            result.items = {str(r[1]) for r in rows}
            orders = Counter()
            for account, key, raw, refund in main.execute("""SELECT o.cookie_id,o.item_id,o.amount,
                    coalesce((SELECT sum(s.cents) FROM seller_refunds s WHERE s.cookie_id=o.cookie_id
                      AND s.order_id=o.order_id),0)
                FROM orders o JOIN cookies c ON c.id=o.cookie_id WHERE c.user_id=? AND o.deleted_at IS NULL
                  AND o.order_status IN ('pending_ship','paid','shipped','completed','2','3','4','11')
                  AND cast(strftime('%s',o.paid_at) as integer) BETWEEN ? AND ?""",(uid,now-30*DAY,now)):
                try:
                    cents = money(raw)*100
                except ValueError:
                    continue
                if cents == int(cents) and 0 <= refund < cents:
                    orders[account,key] += 1
            for a,key,title,first,deleted,off in rows:
                label = topic(title)
                if not label:
                    continue
                count = orders[a,key]
                if count:
                    result.paid[label] += count
                    result.sold[label] += 1
                if count or (first and first<=now-7*DAY and not deleted and not off):
                    result.tested[label] += 1
    except sqlite3.Error:
        # 主库维护时不虚构成交或把未核实的账号计入市场样本。
        return Shop(result.sellers, result.items)
    return result


@dataclass
class Signal:
    sellers: int = 0
    measured: int = 0
    rising: int = 0
    wants: int = 0
    verified: int = 0
    score: float = 0
    new: bool = False
    # 除需求外的四项得分。升温页用单件在所选窗口的净增替换主题需求，避免重复计分。
    support: float = 0
    # 保存实际使用的分项，供升温页解释同一次排序。各窗口共享卖家和成交样本。
    parts: tuple = (0,0,0,0)
    paired: int = 0
    faster: int = 0
    label: str = ''
    tested: int = 0
    sold: int = 0
    paid: int = 0


def signal(records, now, sales, *, known_topic=True):
    """每条记录为卖家、首次观察时间、该链接的有序快照。每卖家只取一条增长最强的链接。"""
    sellers, deltas = {}, {}
    for seller, first, samples in records:
        if not seller or not samples or not 0 <= now-samples[-1]['at'] <= 7*DAY:
            continue
        sellers[seller] = min(first, sellers.get(seller, first))
        obs = today.features(samples, now)
        if not obs:
            continue
        value = (obs['wants'],obs['end'],obs['acceleration'])
        if seller not in deltas or value[:2] > deltas[seller][:2]:
            deltas[seller] = value
    if not sellers:
        return Signal(score=round(15*sales,3), support=15*sales, parts=(0,0,0,15*sales))
    # 只比较终点落在同一批次附近的完整日窗口。不同卖家的同一波增长不重复叠加。
    end = max((v[1] for v in deltas.values()),default=0)
    measured = [v for v in deltas.values() if end-v[1]<=heat.TOLERANCE]
    gains = sorted([v[0] for v in measured if v[0]>0],reverse=True)
    n, r, seen = len(sellers),len(gains),len(measured)
    total = sum(gains)
    new = known_topic and min(sellers.values()) >= now-7*DAY
    # 限制单个头部卖家的影响。第二名很弱时，不能凭卖家数直接拿满验证分。
    shared = min(1, 2*sum(gains[1:])/max(1,total))
    breadth = min(1, (r-1)/2)*shared if r>=2 else 0
    demand = min(1, math.log1p(sum(min(x,30) for x in gains))/math.log(41))
    confidence = min(1, seen/3) * (r/seen if seen else 0)
    # 样本稀疏时不授予低竞争优势。比较近期新增卖家与已有卖家的净增。
    entrants = sum(first>=now-DAY for first in sellers.values())
    # 同期看需求变化和样本卖家增幅，只有两段完整日读数时才比较增长率。
    paired = [(w,a) for w,t,a in measured if a is not None]
    previous = sum(max(0,w-a) for w,a in paired)
    growth = (sum(max(0,w) for w,a in paired)-previous)/max(1,previous)
    supply = entrants/max(1,n-entrants)
    pace = 1 if paired and growth>supply else .75 if paired else .8
    competition = confidence*min(1, 5/n)*shared*min(1,total/(entrants+1))*pace
    faster = sum(1 for w,t,a in measured if w>0 and a is not None and a>0)
    accel = faster/max(1,seen)
    early = .4*new + .6*accel
    parts = (25*competition,20*breadth,15*early,15*sales)
    support = sum(parts)
    return Signal(n,seen,r,total,int(r>=2 and shared>=.25),round(25*demand+support,3),new,support,
                  parts=parts,paired=len(paired),faster=faster)


def market(conn, uid, opts, now, shop, *, series=None, per_item=False):
    groups = defaultdict(list)
    labels, individual = {}, {}
    if series is None:
        series = heat.recent_samples(conn,uid,now)
    visible = set()
    for key,body,first in conn.execute("""SELECT p.item,p.body,p.collected_at FROM products p
        LEFT JOIN sample_visible_history h USING(uid,item)
        LEFT JOIN heat_entities e USING(uid,item)
        WHERE p.uid=?1 AND (h.item IS NOT NULL OR p.imported=1) AND coalesce(e.available,1)=1
        AND NOT EXISTS(SELECT 1 FROM selection_removed x WHERE x.uid=?1 AND x.item=p.item)
        AND NOT EXISTS(SELECT 1 FROM selection_ignored x WHERE x.uid=?1 AND x.item=p.item)""",(uid,)):
        visible.add(key)
        row = json.loads(body)
        seller = str(row.get('seller_id') or '')
        if not seller.isdigit() or shop.owns(row) or not sample_board.eligible_evidence(row,opts):
            continue
        label = topic(row.get('title'))
        samples = [s for s in series.get(key,()) if s['source']!='card' and s['at']<=now]
        if not samples:
            continue
        record = (seller, first or 0, samples)
        if label:
            groups[label].append(record)
            if per_item:
                labels[key] = label
        elif per_item:
            # 未识别用途的链接只参考自身增速，不能相互验证或认定为新方向。
            individual[key] = signal([record],now,0,known_topic=False)
    peers = defaultdict(list)
    for row in conn.execute("""SELECT item,seller,topic,at,wants AS want_count,price,
            NULL AS collect_count,NULL AS browse_count FROM selection_peer p
        WHERE uid=?1 AND at BETWEEN ?2 AND ?3
        AND NOT EXISTS(SELECT 1 FROM selection_removed x WHERE x.uid=?1 AND x.item=p.item)
        AND NOT EXISTS(SELECT 1 FROM selection_ignored x WHERE x.uid=?1 AND x.item=p.item)
        ORDER BY at""",(uid,now-14*DAY,now)):
        if row['item'] not in visible and row['item'] not in shop.items and row['seller'] not in shop.sellers:
            peers[row['item'],row['seller'],row['topic']].append(row)
    for (_,seller,label),samples in peers.items():
        if sample_board.within_price(dict(samples[-1]),opts):
            groups[label].append((seller,samples[0]['at'],samples))
    signals = {label:signal(rows,now,shop.evidence(label)) for label,rows in groups.items()}
    if per_item:
        for label, sig in signals.items():
            sig.label = label
            sig.tested, sig.sold, sig.paid = shop.tested[label], shop.sold[label], shop.paid[label]
        individual.update((key,signals[label]) for key,label in labels.items())
        return individual
    return signals


def terms(conn, uid, now, signals, shop):
    """优先寻找需求旁证，另留一个位置给相邻用途。检索只取短主题，绝不传入订单或描述。"""
    history = dict(conn.execute('SELECT term,at FROM selection_queries WHERE uid=?',(uid,)))
    def eligible(term):
        return LABEL.fullmatch(term) and not UNSAFE.search(term) and history.get(term,-DAY) <= now-12*3600
    direct, broad = [], []
    for label in sorted(set(signals)|set(shop.paid)):
        info = signals.get(label,Signal())
        if not label or not LABEL.fullmatch(label) or UNSAFE.search(label):
            continue
        if info.rising or info.new:
            # 首轮先找第二位卖家，已经验证的方向也会随时间轮换。
            direct.append((history.get(label,0),-int(info.rising==1),-info.score,label))
        for term in variants(label):
            broad.append((history.get(term,0),-shop.evidence(label),-info.score,term))
    chosen = []
    for pool in (direct,broad):
        for *_,term in sorted(pool):
            if eligible(term) and term not in chosen:
                chosen.append(term)
                break
    return chosen


def record_queries(conn, uid, now, queries):
    conn.execute('DELETE FROM selection_queries WHERE uid=? AND at<?',(uid,now-14*DAY))
    conn.executemany('INSERT OR REPLACE INTO selection_queries VALUES(?,?,?)',
                     [(uid,q,now) for q in queries])


def observe_peer(conn, uid, row, now, shop):
    key = row['item_id']
    label = topic(row['title'])
    seller = str(row.get('seller_id') or '')
    wants = row.get('want_count')
    if (not label or not seller.isdigit() or shop.owns(row)
            or type(wants) is not int or wants<0 or not ITEM.fullmatch(key)):
        return
    conn.execute('DELETE FROM selection_peer WHERE uid=? AND item=? AND (seller<>? OR topic<>?)',
                 (uid,key,seller,label))
    conn.execute('INSERT OR REPLACE INTO selection_peer VALUES(?,?,?,?,?,?,?)',
                 (uid,key,seller,label,now,wants,row['price']))


def controls(conn, uid, opts, now, duplicates, shop):
    """每轮至多两次同款核验，优先回访约一天前已读的链接。"""
    conn.execute('DELETE FROM selection_peer WHERE uid=? AND at<?',(uid,now-14*DAY))
    due = []
    for key,seller,last,first in conn.execute("""SELECT item,seller,max(at),min(at) FROM selection_peer p
            WHERE uid=?1
              AND NOT EXISTS(SELECT 1 FROM selection_removed x WHERE x.uid=?1 AND x.item=p.item)
              AND NOT EXISTS(SELECT 1 FROM selection_ignored x WHERE x.uid=?1 AND x.item=p.item)
              AND NOT EXISTS(SELECT 1 FROM products x WHERE x.uid=?1 AND x.item=p.item)
            GROUP BY item,seller HAVING max(at)<=?2 AND min(at)>=?3
            ORDER BY abs(max(at)-?4),item""",(uid,now-DAY+heat.TOLERANCE,now-4*DAY,now-DAY)):
        if seller not in shop.sellers and key not in shop.items and ITEM.fullmatch(key):
            due.append(key)
    fresh = []
    for card in duplicates:
        key = card['item_id']
        if (key in shop.items or not ITEM.fullmatch(key) or not topic(card.get('title'))
                or (card.get('price') and not sample_board.within_price(card,opts))):
            continue
        if conn.execute('SELECT 1 FROM selection_peer WHERE uid=? AND item=?',(uid,key)).fetchone():
            continue
        fresh.append(key)
    return list(dict.fromkeys(due[:1]+fresh[:1]+due[1:]+fresh[1:]))[:2]


def arrange(entries, *, promoted=None):
    """在分页前每五个位置留一个给新方向，名额没有合适候选时自动补齐。"""
    ordered = sorted(entries,key=lambda x:(-x[1].score,x[2]))
    novel = [key for key,sig,_ in ordered if sig.new and not sig.verified]
    placed, result = set(), []
    for key,_,_ in ordered:
        if key in placed:
            continue
        if len(result)%5 == 4:
            other = next((n for n in novel if n not in placed),None)
            if other:
                # 仅标记确实被提前的候选，不能根据筛选后的显示序号猜测。
                if promoted is not None and other != key:
                    promoted.add(other)
                result.append(other)
                placed.add(other)
                if other==key:
                    continue
        result.append(key)
        placed.add(key)
    return result


def score_parts(score, demand, sig, delta):
    """按实际贡献展示到十分位。把舍入余数分给小数余量最大的分项，使合计等于展示总分。"""
    raw = [10*demand, *(10*x*delta/(delta+4) for x in sig.parts)]
    points = [int(x) for x in raw]
    remaining = round(10*score)-sum(points)
    for i in sorted(range(5), key=lambda i:raw[i]-points[i], reverse=True)[:remaining]:
        points[i] += 1
    return [x/10 for x in points]


def order_growth(rows, days, *, signals, now, scores=None):
    """只重排普通列表可比的正增长商品。原始读数及重点观察使用的数组保持原样。"""
    def bucket(row):
        change = row['change'].get('want_count')
        if not change or change['delta'] <= 0:
            return None
        # 完整时段同组，短观测只与相同小时跨度比较。入库至今使用实测累计净增。
        return heat.change_order(change,days)[:2] if days else ('entry',)

    window = scores.setdefault(str(days or 'entry'), {}) if scores is not None else None
    ordered = []
    for group, matches in groupby(rows, key=bucket):
        batch = list(matches)
        if group is None:
            ordered.extend(batch)
            continue
        # 输入已按净增降序。同组最高值用于压缩极端增量，小样本不放大微弱增长。
        peak = batch[0]['change']['want_count']['delta']
        scale = math.log1p(max(40, peak))
        by_id = {}
        entries = []
        for index, row in enumerate(batch):
            key = row['item']
            by_id[key] = row
            change = row['change']['want_count']
            fresh = 0 <= now-change['to'] <= heat.FRESH
            sig = signals.get(key) if fresh else None
            sig = sig or Signal()
            # 少数新增想要容易受偶然波动影响。净增四个时采用一半旁证分，单次新增不占探索位。
            delta = change['delta']
            demand = 25 * math.log1p(delta) / scale
            score = demand + sig.support * delta / (delta + 4)
            if window is not None:
                window[key] = dict(total=round(10*score)/10, points=score_parts(score,demand,sig,delta), peak=peak)
                if not fresh:
                    window[key]['stale'] = True
            entries.append((key, replace(sig, score=score, new=sig.new and delta>=2), index))
        promoted = set()
        ordered.extend(by_id[key] for key in arrange(entries, promoted=promoted))
        if window is not None:
            for key in promoted:
                window[key]['explore'] = True
    return ordered


def recent_growth(conn, uid, opts, now, database):
    """与复查共享本地实测样本，读取时计算一次，部分复查也能立即反映在排序中。"""
    series = heat.recent_samples(conn,uid,now)
    rank = None
    scores = {}
    if opts['sort'] == 'want_count' and series:
        # 历史和主动导入不受新采集的限价约束。只有核验过的网盘商品参与市场评分。
        signals = market(conn,uid,dict(opts,minimum='',maximum=''),now,shop(database,uid,now),
                         series=series,per_item=True)
        rank = partial(order_growth, signals=signals, now=now, scores=scores)
    history = heat.state(conn,uid,now,opts['minimum'],opts['maximum'],opts['sort'],
                         series=series,rank_growth=rank)
    if scores:
        # 数值只取排序用的同一快照。按商品 ID 共用一次佐证，避免四个窗口重复传输。
        used = {k for window in scores.values() for k,detail in window.items() if not detail.get('stale')}
        history['growth_scores'] = scores
        history['growth_evidence'] = {
            k:dict(topic=s.label,sellers=s.sellers,measured=s.measured,rising=s.rising,
                   verified=bool(s.verified),new=s.new,paired=s.paired,faster=s.faster,
                   tested=s.tested,sold=s.sold,paid=s.paid)
            for k,s in signals.items() if k in used}
    return history


def prioritize(conn, uid, opts, now, shop):
    signals = market(conn,uid,opts,now,shop)
    entries = []
    for key,body in conn.execute("""SELECT p.item,p.body FROM products p
            JOIN sample_visible_history h USING(uid,item) LEFT JOIN heat_entities e USING(uid,item)
            WHERE p.uid=? AND h.current=1 AND coalesce(e.available,1)=1""",(uid,)):
        row = json.loads(body)
        if row.get('want_count') is None or shop.owns(row) or not sample_board.eligible_evidence(row,opts):
            continue
        label = topic(row['title'])
        sig = signals.get(label, Signal())
        entries.append((key,sig,sample_board.board_key(row,heat.HEAT_METRICS)))
    conn.execute('DELETE FROM selection_priority WHERE uid=?',(uid,))
    conn.executemany('INSERT INTO selection_priority VALUES(?,?,?)',
                     [(uid,key,i) for i,key in enumerate(arrange(entries))])
    return signals


def outcomes(conn,uid,database,now,ranked):
    """只跟踪实际入榜来源。首周发布，随后七天成交，满两周后统一纳入分母。"""
    conn.execute('DELETE FROM selection_ranked WHERE uid=? AND at<?',(uid,now-44*DAY))
    conn.executemany('INSERT OR IGNORE INTO selection_ranked VALUES(?,?,?)',[(uid,k,now) for k in ranked])
    cohort = dict(conn.execute('SELECT item,at FROM selection_ranked WHERE uid=? AND at<=?',
                                (uid,now-14*DAY)))
    trials = {b:(k,a) for k,a,b in conn.execute('SELECT item,target,batch FROM selection_trials WHERE uid=?',
                                              (uid,)) if k in cohort}
    launches = {}
    first = {}
    if trials:
        try:
            with closing(sqlite3.connect(database,uri=True,timeout=2)) as main:
                main.execute('PRAGMA query_only=ON')
                for b,a,i,started,paid,amount,refund in main.execute("""
                    WITH live AS (
                      SELECT b.id,r.cookie_id,r.item_id,cast(strftime('%s',r.updated_at) AS integer) started
                      FROM item_publish_batches b JOIN item_publish_batch_rows r ON b.id=r.batch_id
                      JOIN cookies c ON c.id=r.cookie_id AND c.user_id=b.user_id
                      WHERE b.user_id=? AND b.total_count=1 AND r.status='success' AND r.item_id<>''
                        AND b.id IN (SELECT value FROM json_each(?)))
                    SELECT l.id,l.cookie_id,l.item_id,l.started,cast(strftime('%s',o.paid_at) AS integer),o.amount,
                       coalesce((SELECT sum(s.cents) FROM seller_refunds s
                         WHERE s.cookie_id=l.cookie_id AND s.order_id=o.order_id),0)
                    FROM live l LEFT JOIN orders o ON o.cookie_id=l.cookie_id AND o.item_id=l.item_id
                       AND o.deleted_at IS NULL AND o.order_status IN ('pending_ship','paid','shipped','completed','2','3','4','11')
                    ORDER BY l.started,l.id""",(uid,json.dumps(list(trials)))):
                    key,target = trials[b]
                    if a!=target or started is None or not cohort[key]<=started<cohort[key]+7*DAY:
                        continue
                    # 多账号铺货以最早发布的一个链接为准，避免同一推荐算多次。
                    if launches.setdefault(key,b)!=b or not paid or not started<=paid<started+7*DAY:
                        continue
                    try:
                        cents = money(amount)*100
                    except ValueError:
                        continue
                    if cents == int(cents) and 0<=refund<cents:
                        first[key] = min(first.get(key,7*DAY), paid-started)
        except sqlite3.Error:
            return None
    report = dict(recommended=len(cohort),launched=len(launches),sold=len(first),
                  seven_day_rate=len(first)/len(launches) if launches else None,
                  sales_per_100=100*len(first)/len(cohort) if cohort else None,
                  mean_first_hours=sum(first.values())/3600/len(first) if first else None)
    conn.execute('INSERT OR REPLACE INTO selection_results VALUES(?,?,?)',(uid,now,json.dumps(report)))
    return report
