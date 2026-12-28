"""按真实付款、详情核验和新方向轮换卖家，各用户独立分配详情读取机会。"""
import json
import math
from today import identity, similar
from market import BAIDU, DIGITAL, EXCLUDED, cloud_delivery_evidence
import re
from collections import Counter, defaultdict
from market import ITEM, HEAT_METRICS, within_price, file_evidence
from sample_board import eligible_evidence, PAGE_SIZE, MAX_LEADS

SCHEMA = """
CREATE TABLE IF NOT EXISTS selection_ignored(
 uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS selection_origins(
 uid INTEGER NOT NULL,item TEXT NOT NULL,source TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS selection_probes(
 uid INTEGER NOT NULL,seller TEXT NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,
 seller_cards INTEGER NOT NULL,related_cards INTEGER NOT NULL,PRIMARY KEY(uid,seller));
CREATE TABLE IF NOT EXISTS selection_yields(
 id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,at INTEGER NOT NULL,policy TEXT NOT NULL,
 origin TEXT NOT NULL,lead TEXT NOT NULL,checked INTEGER NOT NULL,ranked INTEGER NOT NULL,
 CHECK(checked>0 AND ranked>=0 AND ranked<=checked));
CREATE INDEX IF NOT EXISTS selection_yields_recent ON selection_yields(uid,at);
"""
SOURCES={'seller':'卖家主页','related':'商品关联','home':'首页采集'}

def inventory(conn,uid,opts):
    """按最新卖家说明重新核验历史，原始记录不动。"""
    for r in conn.execute("""SELECT p.item,p.body,p.collected_at,p.imported,h.current,
            coalesce(o.source,case when p.imported then '分享导入' else '既有采集' end) origin,
            i.at ignored
        FROM products p LEFT JOIN sample_visible_history h USING(uid,item)
        LEFT JOIN heat_entities e USING(uid,item) LEFT JOIN selection_origins o USING(uid,item)
        LEFT JOIN selection_ignored i USING(uid,item)
        WHERE p.uid=? AND (h.item IS NOT NULL OR p.imported=1) AND coalesce(e.available,1)=1
        ORDER BY p.collected_at DESC,p.item""",(uid,)):
        p=json.loads(r['body'])
        evidence=eligible_evidence(p,opts)
        if evidence:
            yield dict(p,file_evidence=evidence,collected_at=r['collected_at'],source=r['origin'],
                       ignored=bool(r['ignored']),imported=bool(r['imported']))

def library(conn,uid,opts,page):
    if type(page) is not int or page<1:
        raise ValueError('页码必须是大于零的整数')
    rows=[p for p in inventory(conn,uid,opts) if not p['imported']]
    pages=max(1,(len(rows)+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(page,pages)
    keys=('item_id','title','price','file_evidence','source','collected_at','images','seller','seller_url','url','category','ignored',*HEAT_METRICS)
    return dict(total=len(rows),pages=pages,page=page,items=[{k:p.get(k) for k in keys}
                for p in rows[(page-1)*PAGE_SIZE:page*PAGE_SIZE]])

def demand(conn,uid,outcomes):
    """只信任本用户已关联的真实付款，整单退款或账款不明时不计。"""
    paid={r['item'] for r in outcomes if r['paid'] and not r['uncertain'] and r['gross']>r['refunds']}
    # 老批次可能只剩发布时保存的标题；仅用作选题，不将其误认成合格商品。
    proven=[identity(r['title']) for r in outcomes if r['item'] in paid and r.get('title')
            and r['paid'] and not r['uncertain'] and r['gross']>r['refunds']]
    familiar=[]
    for r in conn.execute("""SELECT p.item,p.body,p.imported,h.item archived FROM products p
         LEFT JOIN sample_visible_history h USING(uid,item) WHERE p.uid=?""",(uid,)):
        p=json.loads(r['body'])
        ident=identity(p.get('title',''))
        if r['item'] in paid:
            proven.append(ident)
        if r['imported'] or r['archived']:
            familiar.append(ident)
    return paid,proven,familiar


BASE_SHARES = {'seller': .45, 'related': .35, 'home': .20}
WINDOW = 7 * 86400
# 旧版常见上限为首页、两张入口页、38 个详情。增加入口时等额减去详情。
PAGE_BUDGET = 41
SPOT_CHECKS = 2


def policy_key(opts):
    return json.dumps([opts['minimum'], opts['maximum'], opts['sort']])


def feedback(conn, uid, opts, now):
    """只用同用户、同筛选条件下实读详情的入榜率。少量样本向整体均值收缩。"""
    checked, hits = Counter(), Counter()
    leads, useful = Counter(), Counter()
    for origin, lead, n, k in conn.execute("""
            SELECT origin,lead,sum(checked),sum(ranked) FROM selection_yields
            WHERE uid=? AND at BETWEEN ? AND ? AND policy=?
            AND NOT EXISTS (SELECT 1 FROM sample_duplicates d
                WHERE d.uid=selection_yields.uid AND d.seen=selection_yields.at)
            GROUP BY origin,lead""",
            (uid, now-WINDOW, now, policy_key(opts))):
        checked[origin] += n
        hits[origin] += k
        if lead:
            leads[lead] += n
            useful[lead] += k
    if not checked:
        return BASE_SHARES.copy(), {}
    baseline = (sum(hits.values()) + 2) / (sum(checked.values()) + 20)

    def boost(n, k):
        rate = (k + 20 * baseline) / (n + 20)
        return max(.7, min(1.4, math.sqrt(rate / baseline)))

    # 保留所有入口的机会，连续空轮也不会把某一来源永久关闭。
    raw = {o: w * boost(checked[o], hits[o]) for o, w in BASE_SHARES.items()}
    total = sum(raw.values())
    shares = {o: .5 * (raw[o] / total + BASE_SHARES[o]) for o in raw}
    return shares, {key: boost(n, useful[key]) for key, n in leads.items()}


def save_feedback(conn, uid, opts, at, cards, details, ranked_ids):
    """未返回的详情没有核验结论，不记为失败。仅保存每个入口的汇总。"""
    by_id = {c['item_id']: c for c in cards}
    checked, hits = Counter(), Counter()
    for key in {r['item_id'] for r in details}:
        card = by_id[key]
        group = (card.get('origin', 'home'), card.get('lead', ''))
        checked[group] += 1
        hits[group] += int(key in ranked_ids)
    conn.execute('DELETE FROM selection_yields WHERE uid=? AND at<?', (uid, at-WINDOW))
    conn.executemany("""INSERT INTO selection_yields(uid,at,policy,origin,lead,checked,ranked)
                        VALUES(?,?,?,?,?,?,?)""",
                     [(uid, at, policy_key(opts), o, lead, n, hits[o, lead])
                      for (o, lead), n in checked.items()])


def matches(ident, proven):
    """没有明确类目的新方向也可以通过标题相似性关联真实付款。"""
    return bool(ident[0]) and any((ident[1] and ident[1] == old[1]) or similar(ident, old)
                                  or len(ident[2] & old[2]) >= 3 for old in proven)


def growth(conn, uid, key, now):
    rows = conn.execute("""SELECT at,want_count FROM heat_samples WHERE uid=? AND item=?
        AND want_count IS NOT NULL AND source!='card' AND at BETWEEN ? AND ? ORDER BY at DESC""",
        (uid, key, now-44*3600, now)).fetchall()
    if not rows or now-rows[0][0] > 64800:
        return 0
    day = [r for r in rows if 79200 <= rows[0][0] - r[0] <= 93600]
    if not day:
        return 0
    base = min(day, key=lambda r: abs(rows[0][0] - r[0] - 86400))
    return rows[0][1] - base[1]


def seeds(conn, uid, opts, now, paid=(), proven=(), quality=None, shop=None, signals=None):
    """从合格商品中选不同卖家，兼顾成交方向、有效来源、未探访或久未探访的方向。"""
    previous = {r['seller']: r for r in conn.execute(
        'SELECT * FROM selection_probes WHERE uid=?', (uid,))}
    candidates = []
    for p in inventory(conn, uid, opts):
        seller, key = str(p.get('seller_id') or ''), p['item_id']
        if p['ignored'] or not re.fullmatch('[0-9]{1,24}', seller) or not ITEM.fullmatch(key):
            continue
        if shop and shop.owns(p):
            continue
        last = previous.get(seller)
        if last and last['at'] > now - 21600:
            continue
        ident = identity(p.get('title') or '')
        fresh = not last or now - last['at'] >= 86400
        sale = 2 if key in paid else int(matches(ident, proven))
        # 同卖家一天只享受一次成交优先，关联入口也尽量更换商品。
        change = growth(conn, uid, key, now)
        score = (10 * (sale if fresh else 0) + 10 * ((quality or {}).get(seller, 1) - 1)
                 + min(5, math.log1p(max(0, change))) + .4 * math.log1p(p.get('want_count') or 0)
                 - 3 * bool(last and last['item'] == key))
        if signals:
            from opportunity import topic
            signal = signals.get(topic(p['title']))
            if signal:
                score += signal.score / 5
        candidates.append((seller, key, ident, score, last['at'] if last else 0))
    chosen, topics = [], []
    while candidates and len(chosen) < MAX_LEADS:
        def order(row):
            seller, key, ident, score, seen = row
            repeated = any((ident[1] and ident[1] == old[1]) or similar(ident, old) for old in topics)
            # 最后一个名额专门给陌生方向和未访问卖家，不让历史成交锁死选题。
            if len(chosen) == MAX_LEADS - 1:
                return (repeated, seen, -score, key)
            return (repeated, -score, seen, key)
        seller, key, ident, _, _ = min(candidates, key=order)
        chosen.append(dict(seller=seller, item=key))
        topics.append(ident)
        candidates = [row for row in candidates if row[0] != seller]
    return chosen


def seed(conn, uid, opts, now, paid=()):
    """兼容单入口检查。"""
    return next(iter(seeds(conn, uid, opts, now, paid)), None)


def plan(cards, ids, opts, proven=(), familiar=(), shares=None, lead_count=1,
         *, query_count=0, peer_count=0, signals=None):
    """按入口权重交错安排核验。入口缺货时，名额自动分给其他仍有候选的入口。"""
    shares = shares or BASE_SHARES
    if query_count:
        shares = {**{k:.7*v for k,v in shares.items()},'query':.30}
    by_id = {c['item_id']: c for c in cards}
    pools = defaultdict(list)
    info, outside = {}, []
    for key in dict.fromkeys(ids):
        card = by_id[key]
        origin = card.get('origin', 'home')
        if origin not in shares:
            continue
        title = card.get('title') or ''
        ident = identity(title)
        familiar_title = bool(ident[0]) and any(similar(ident, old) for old in familiar)
        digital = bool(DIGITAL.search(title) or file_evidence(card))
        baidu = bool(re.search(BAIDU, title))
        # 标题未提百度网盘仍保留核验机会，实际交付只由详情判断。
        score = (9 * bool(cloud_delivery_evidence(card)) + 5 * baidu + 4 * digital
                 + 5 * matches(ident, proven) + min(5, math.log1p(card.get('interest') or 0))
                 - 6 * familiar_title - 15 * bool(EXCLUDED.search(title))
                 - 8 * ('夸克' in title and not baidu))
        if signals:
            from opportunity import topic
            signal = signals.get(topic(title))
            if signal:
                score += signal.score/6
        priced = card.get('price') not in (None, '')
        if priced and not within_price(card, opts):
            outside.append((-score, key))
            continue
        info[key] = (score + 3 * priced, ident, familiar_title, card.get('lead'))
        pools[origin].append(key)

    budget = max(0, min(38, PAGE_BUDGET - 1 - 2 * lead_count - query_count) - peer_count)
    picked, topics = [], []
    counts, leads = Counter(), Counter()
    while len(picked) < budget and pools:
        origin = min(pools, key=lambda o: ((counts[o] + .5) / shares[o], -shares[o], o))

        def preference(key):
            value, ident, duplicate, lead = info[key]
            repeated = bool(ident[0]) and any(similar(ident, old) for old in topics)
            # 同一入口的重复标题和同一卖家的连续推荐后移，定期优先陌生方向。
            return (-(value - 7 * repeated - 4 * (len(picked) % 4 == 3 and duplicate)
                      - (.6 * leads[lead] if lead else 0)), key)

        key = min(pools[origin], key=preference)
        picked.append(key)
        topics.append(info[key][1])
        leads[info[key][3]] += 1
        counts[origin] += 1
        pools[origin].remove(key)
        if not pools[origin]:
            del pools[origin]
    # 仅用剩余名额抽查标价与实价不一致的卡片，所有入口合计最多两件。
    picked.extend(k for _, k in sorted(outside)[:min(SPOT_CHECKS, budget-len(picked))])
    labels = dict(SOURCES,query='主题拓展')
    return picked, {k: labels[by_id[k].get('origin', 'home')] for k in picked}
