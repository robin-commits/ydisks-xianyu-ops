"""从账号实际看到的推荐卡片和已核验详情生成样本榜，按用户和商品去重。"""
import hashlib
import heapq
import math
import json
import re
import resource_match
from market import DEFAULT, HEAT_METRICS, cloud_delivery_evidence, direct_id, file_evidence, within_price

SCHEMA = """
CREATE TABLE IF NOT EXISTS selection_priority(
 uid INTEGER NOT NULL,item TEXT NOT NULL,position INTEGER NOT NULL,PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS sample_recent(
 uid INTEGER NOT NULL,item TEXT NOT NULL,fingerprint TEXT NOT NULL,checked INTEGER NOT NULL,
 PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS sample_diagnostics(
 id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,account TEXT NOT NULL,seen INTEGER NOT NULL,
 homepage INTEGER NOT NULL,archived INTEGER NOT NULL,recent INTEGER NOT NULL,details INTEGER NOT NULL,
 unavailable INTEGER NOT NULL,price INTEGER NOT NULL,delivery INTEGER NOT NULL,missing INTEGER NOT NULL,ranked INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sample_diagnostics_recent ON sample_diagnostics(uid,seen);
CREATE TABLE IF NOT EXISTS sample_holds(uid INTEGER PRIMARY KEY,reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample_preferences(uid INTEGER PRIMARY KEY,options TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample_status(uid INTEGER PRIMARY KEY,seen INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sample_collection_counts(
 uid INTEGER PRIMARY KEY,seen INTEGER NOT NULL,homepage INTEGER NOT NULL,
 candidates INTEGER NOT NULL,details INTEGER NOT NULL,ranked INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS collection_history(
 uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,body TEXT NOT NULL,first_seen INTEGER NOT NULL,
 current INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS sample_duplicates(
 uid INTEGER NOT NULL,item TEXT NOT NULL,original TEXT NOT NULL,seen INTEGER NOT NULL,
 PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS selection_removed(
 uid INTEGER NOT NULL,item TEXT NOT NULL,target TEXT NOT NULL,batch TEXT NOT NULL,at INTEGER NOT NULL,
 PRIMARY KEY(uid,item));
CREATE VIEW IF NOT EXISTS sample_visible_history AS
 SELECT h.* FROM collection_history h WHERE NOT EXISTS
 (SELECT 1 FROM sample_duplicates d WHERE d.uid=h.uid AND d.item=h.item)
 AND NOT EXISTS (SELECT 1 FROM selection_removed r WHERE r.uid=h.uid AND r.item=h.item);
CREATE INDEX IF NOT EXISTS collection_history_recent ON collection_history(uid,at DESC,item);
"""
RECHECK_AFTER = 6 * 3600
DETAIL_BATCH_SIZE = 3
PAGE_SIZE = 10
MAX_LEADS = 3
HISTORY_LIMIT = 500


def cards_from_links(links):
    cards = {}
    for link in links:
        try:
            key=direct_id(link['url'])
        except ValueError:
            continue
        if not key:
            continue
        text=str(link.get('text') or '').strip()
        price=re.search(r'[¥￥]\s*(\d+(?:\.\d{1,2})?)',text)
        title=(text[:price.start()] if price else text).strip() or str(link.get('alt') or '')
        card=dict(item_id=key,title=title[:500],price=price[1] if price else '')
        # 卡片只用于分配详情读取机会，不能写作实测指标。
        hint=re.search(r'(?<![0-9.])([0-9]{1,7}(?:[.][0-9]{1,2})?)\s*(万|千)?\+?\s*人?想要',text)
        if hint:
            card['interest']=int(float(hint[1])*{'万':10000,'千':1000,None:1}[hint[2]])
        previous=cards.get(key)
        if previous is None or (bool(card['price']),len(title))>(bool(previous['price']),len(previous['title'])):
            cards[key]=card
    return list(cards.values())


def detail_plan(conn, uid, cards, opts, now, *, peers=None):
    # 数据按用户合并。复查负责已保存的商品，未取到详情的卡片下次仍可尝试。
    known = {r[0] for r in conn.execute("""SELECT item FROM collection_history WHERE uid=?1
        UNION SELECT item FROM selection_origins WHERE uid=?1
        UNION SELECT item FROM selection_removed WHERE uid=?1
        UNION SELECT item FROM products WHERE uid=?1 AND imported=1""", (uid,))}
    archived = resource_match.inventory(conn, uid, titles_only=True).titles
    rejected = dict(conn.execute("""SELECT item,fingerprint FROM sample_recent
        WHERE uid=? AND checked>?""", (uid, now-RECHECK_AFTER)))
    unique = {card['item_id']: card for card in cards}
    priorities, fingerprints = {}, {}
    stats = dict(homepage=len(unique), archived=0, recent=0, unavailable=0, price=0, delivery=0, missing=0)
    for key, card in unique.items():
        if key in known:
            stats['archived'] += 1
            continue
        fields = [card.get('title'), card.get('price'), opts['minimum'], opts['maximum']]
        fingerprint = hashlib.sha256(json.dumps(fields).encode()).hexdigest()
        if rejected.get(key) == fingerprint:
            stats['recent'] += 1
            continue
        if resource_match.title_key(card) in archived:
            if peers is not None:
                peers.append(card)
            stats['archived'] += 1
            continue
        outside = bool(card.get('price')) and not within_price(card, opts)
        clue = 0 if cloud_delivery_evidence(card) else 1 if file_evidence(card) else 2
        priorities[key] = (outside, clue, -int(card.get("interest") or 0), key)
        fingerprints[key] = fingerprint
    # 在各来源分配名额前合并同名卡片，优先价格合适、有交付证据、想要人数多的链接。
    picked, titles = [], set()
    for key in sorted(priorities, key=priorities.get):
        title = resource_match.title_key(unique[key])
        if title and title in titles:
            if peers is not None:
                peers.append(unique[key])
            continue
        titles.add(title)
        picked.append(key)
    return picked, fingerprints, stats


def diagnostics(conn, uid, seen, now):
    row = conn.execute("""SELECT account,archived,recent,unavailable,price,delivery,missing
        FROM sample_diagnostics WHERE uid=? AND seen=? ORDER BY id DESC LIMIT 1""", (uid, seen)).fetchone()
    accounts = conn.execute("""SELECT account,count(*) AS runs,sum(details) AS details,sum(ranked) AS ranked
        FROM sample_diagnostics WHERE uid=? AND seen>=? GROUP BY account ORDER BY sum(ranked) DESC, account""",
        (uid, now-7*86400))
    return dict(last=dict(row) if row else None, accounts=[dict(r) for r in accounts])


def options(conn,uid,defaults):
    row=conn.execute('SELECT options FROM sample_preferences WHERE uid=?',(uid,)).fetchone()
    return json.loads(row[0]) if row else defaults


def screen(item, opts):
    if item.get('status') not in ('在线', '在售'):
        return None, 'unavailable'
    if item.get('price_kind') != 'fixed' or not within_price(item, opts):
        return None, 'price'
    evidence = cloud_delivery_evidence(item)
    if not evidence:
        return None, 'delivery'
    return evidence, 'missing' if item.get(opts['sort']) is None else None


def eligible_evidence(item, opts):
    return screen(item, opts)[0]


def board_key(item,keys):
    """按用户选择的指标为主，兼顾其他实测热度与收藏、想要相对浏览的强度。"""
    values=[item.get(k) for k in keys]
    def valid(n):
        return type(n) is int and n>=0
    # 对数减弱历史累计大数的影响。浏览量和互动量必须来自同一详情。
    score=sum(weight*math.log1p(n) for weight,n in zip((.78,.12,.10),values) if valid(n))
    views=item.get('browse_count')
    if valid(views) and views:
        for k in ('want_count','collect_count'):
            n=item.get(k)
            if valid(n) and n<=views:
                # 等效加 100 次浏览，压低小样本偶然的高互动比例。
                score+=.09*math.log1p(100*n/(views+100))
    return (-score, *(-n if valid(n) else 1 for n in values),item['item_id'])

def distinct_details(conn, uid, opts, items, *, upgrading=False):
    """按榜单顺序保留同一资源最好的合格详情，原归档优先于所有新链接。"""
    index = resource_match.inventory(conn, uid, archives_only=upgrading)
    keys = [opts['sort'], *(m for m in HEAT_METRICS if m != opts['sort'])]
    def order(item):
        return (item.get(keys[0]) is None, board_key(item, keys))

    for item in sorted(items, key=order):
        original = index.match(item)
        if not original:
            index.add(item)
        yield item, original


def reconcile_current(conn, uid, opts, protected_history):
    """仅标记升级前本轮的重发链接，保留原始记录、上架关系及观测。"""
    items = [json.loads(r[0]) for r in conn.execute("""
        SELECT p.body FROM sample_visible_history h JOIN products p USING(uid,item)
        WHERE h.uid=? AND h.current=1 ORDER BY p.item""", (uid,))]
    if not items:
        return
    row = conn.execute('SELECT seen FROM sample_status WHERE uid=?', (uid,)).fetchone()
    seen = row[0] if row else 0
    protected = protected_history(conn, uid)
    duplicates = [(uid, item['item_id'], original, seen)
                  for item, original in distinct_details(conn, uid, opts, items, upgrading=True)
                  if original and original != item['item_id'] and item['item_id'] not in protected]
    if duplicates:
        conn.executemany('INSERT INTO sample_duplicates VALUES(?,?,?,?)', duplicates)
        result = board(conn, uid, opts)
        ranked = result['eligible'] - result['missing']
        for table in ('sample_collection_counts', 'sample_diagnostics'):
            conn.execute(f'UPDATE {table} SET ranked=? WHERE uid=? AND seen=?', (ranked, uid, seen))


def board(conn,uid,opts,page=1,*,ranked_ids=None):
    if type(page) is not int or page<1:
        raise ValueError('页码必须是大于零的整数')
    products=conn.execute('SELECT count(*) FROM products WHERE uid=?',(uid,)).fetchone()[0]
    page=min(page,max(1,(products+PAGE_SIZE-1)//PAGE_SIZE))
    eligible=missing=0
    keys=[opts['sort'],*(m for m in HEAT_METRICS if m!=opts['sort'])]
    positions = {}
    if keys[0]=='want_count':
        positions = dict(conn.execute('SELECT item,position FROM selection_priority WHERE uid=?',(uid,)))
    def scored():
        nonlocal eligible,missing
        for row in conn.execute("""SELECT p.body,coalesce(e.available,1) available FROM products p
                JOIN sample_visible_history h ON h.uid=p.uid AND h.item=p.item
                LEFT JOIN heat_entities e ON e.uid=p.uid AND e.item=p.item WHERE p.uid=? AND h.current=1""",(uid,)):
            item=json.loads(row['body'])
            if not row['available']:
                continue
            evidence=eligible_evidence(item,opts)
            if not evidence:
                continue
            eligible+=1
            if item.get(keys[0]) is None:
                missing+=1
                continue
            # 来源统计覆盖所有分页，但只采集真实入榜 ID，不改变页面响应。
            if ranked_ids is not None:
                ranked_ids.add(item['item_id'])
            # 排序堆只保留指标和商品 ID，完整描述与图片仅为当前页读取。
            yield (positions.get(item['item_id'],len(positions)),*board_key(item,keys)),evidence
    top=heapq.nsmallest(page*PAGE_SIZE,scored(),key=lambda entry:entry[0])
    pages=max(1,(eligible-missing+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(page,pages)
    items=[]
    for score,evidence in top[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
        row=conn.execute('''SELECT p.body,p.collected_at FROM products p JOIN collection_history h
            ON h.uid=p.uid AND h.item=p.item WHERE p.uid=? AND p.item=?''',(uid,score[-1])).fetchone()
        items.append(dict(json.loads(row['body']),file_evidence=evidence,collected_at=row['collected_at']))
    seen=conn.execute('SELECT max(seen) FROM sample_status WHERE uid=?',(uid,)).fetchone()[0]
    # 数量仅对应已成功换榜的同一次采集，旧记录缺失时保留未知值。
    counts=conn.execute('SELECT homepage,candidates,details,ranked FROM sample_collection_counts WHERE uid=? AND seen=?',(uid,seen)).fetchone()
    return dict(sort=opts['sort'],minimum=opts['minimum'],maximum=opts['maximum'],total=eligible,checked=eligible,eligible=eligible,missing=missing,captured=seen,collection_counts=dict(counts) if counts else None,page=page,page_size=PAGE_SIZE,pages=pages,items=items)

def record(conn,uid,item,at,source,evidence,current=False):
    fields=('item_id','title','price',*HEAT_METRICS)
    body={key:item.get(key) for key in fields}
    body.update(file_evidence=evidence,source=source)
    saved=conn.execute('SELECT collected_at FROM products WHERE uid=? AND item=?',(uid,item['item_id'])).fetchone()
    first_seen=saved[0] if saved and saved[0] is not None else at
    # 只有首次采到的首页商品进入本轮榜，复查和重复导入保留其原有归属。
    conn.execute("""INSERT INTO collection_history(uid,item,at,body,first_seen,current) VALUES(?,?,?,?,?,?)
        ON CONFLICT(uid,item) DO UPDATE SET at=excluded.at,body=excluded.body
        WHERE excluded.at>=collection_history.at""",(uid,item['item_id'],at,json.dumps(body,ensure_ascii=False),first_seen,int(current)))


def restore_history(conn):
    """旧版漏归档详情只按既有真实详情观测恢复，沿用实际时间和指标。"""
    for row in conn.execute("""SELECT p.uid,p.item,p.body FROM products p
            LEFT JOIN collection_history h ON h.uid=p.uid AND h.item=p.item
            WHERE h.item IS NULL""").fetchall():
        uid,key=row['uid'],row['item']
        pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
        opts=options(conn,uid,{**DEFAULT,**(json.loads(pref[0]) if pref else {})})
        item=json.loads(row['body'])
        evidence=eligible_evidence(item,opts)
        if not evidence:
            continue
        sample=conn.execute("""SELECT * FROM heat_samples WHERE uid=? AND item=?
            AND source='detail' AND at>0 ORDER BY at DESC LIMIT 1""",(uid,key)).fetchone()
        if sample is None:
            continue
        item.update({metric:sample[metric] for metric in HEAT_METRICS})
        item['detail_checked_at']=sample['at']
        item.pop('detail_reused',None)
        conn.execute('UPDATE products SET body=? WHERE uid=? AND item=?',
                     (json.dumps(item,ensure_ascii=False),uid,key))
        record(conn,uid,item,sample['at'],'既有详情恢复',evidence)
        conn.execute("""UPDATE collection_history SET first_seen=(SELECT min(at) FROM heat_samples
            WHERE uid=?1 AND item=?2 AND source='detail' AND at>0) WHERE uid=?1 AND item=?2""",(uid,key))


def history_evictions(conn, uid, now, protected_history):
    """只从页面可见的非本轮历史选择淘汰对象。可独立执行只读预演。"""
    # 本模块也供独立浏览器读取器使用，仅历史维护需要升温模块。
    import heat_history as heat

    rows = conn.execute("""SELECT h.item,h.first_seen,h.at,coalesce(e.watched,0) watched,
            coalesce(e.available,1) available
        FROM sample_visible_history h LEFT JOIN heat_entities e USING(uid,item)
        WHERE h.uid=? AND h.current=0 ORDER BY h.item DESC""", (uid,)).fetchall()
    if len(rows) <= HISTORY_LIMIT:
        return []
    # 成功发布的来源额外保留，发布库暂时不可用时同样保留所有关联来源。
    protected = protected_history(conn, uid)
    ordinary = [row for row in rows if row['item'] not in protected]
    excess = len(ordinary) - HISTORY_LIMIT
    if excess <= 0:
        return []

    # 重点观察和入库七天内的商品不可淘汰。保护项占满时允许临时超额。
    candidates = [row for row in ordinary if not row['watched']
                  and row['first_seen'] < now - 7*heat.DAY]
    if not candidates:
        return []
    by_item = heat.recent_samples(conn, uid, now)

    def priority(row):
        signal = heat.retention_signal(by_item.get(row['item'], ()), now) if row['available'] else (0,)
        return signal, row['at']

    return [row['item'] for row in sorted(candidates, key=priority)[:excess]]


def prune_history(conn, uid, now, protected_history):
    # 同一事务内计算并执行，避免选择之后的观察状态变更。沿用独立导入与发布记录。
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    for key in history_evictions(conn, uid, now, protected_history):
        conn.execute('DELETE FROM collection_history WHERE uid=? AND item=?',(uid,key))
        keep=conn.execute("""SELECT 1 FROM products WHERE uid=?1 AND item=?2 AND imported=1
            UNION ALL SELECT 1 FROM listings WHERE uid=?1 AND item=?2
            UNION ALL SELECT 1 FROM heat_entities WHERE uid=?1 AND item=?2 AND watched=1 LIMIT 1""",(uid,key)).fetchone()
        if not keep:
            for table in ('products','heat_samples','heat_entities','heat_materials','detail_cache','heat_reviewed','heat_attempts'):
                conn.execute(f'DELETE FROM {table} WHERE uid=? AND item=?',(uid,key))


def discard(conn,uid,key,protected_history):
    # 只在有发布关联时核验批次，避免普通不合格候选触发跨库读取。
    linked = conn.execute('SELECT 1 FROM listings WHERE uid=? AND item=? LIMIT 1', (uid,key)).fetchone()
    if linked and key in protected_history(conn, uid):
        return
    # 发布关联、手动导入和重点复查各自持有商品记录。它们不需要出现在采集历史里。
    conn.execute('DELETE FROM collection_history WHERE uid=? AND item=?',(uid,key))
    conn.execute('DELETE FROM detail_cache WHERE uid=? AND item=?',(uid,key))
    keep=conn.execute("""SELECT 1 FROM products WHERE uid=?1 AND item=?2 AND imported=1
        UNION ALL SELECT 1 FROM listings WHERE uid=?1 AND item=?2
        UNION ALL SELECT 1 FROM heat_entities WHERE uid=?1 AND item=?2 AND watched=1 LIMIT 1""",(uid,key)).fetchone()
    if keep:
        conn.execute("UPDATE heat_entities SET available=0 WHERE uid=? AND item=?",(uid,key))
    else:
        for table in ('products','heat_samples','heat_entities','heat_materials'):
            conn.execute(f'DELETE FROM {table} WHERE uid=? AND item=?',(uid,key))


def migrate(conn,protected_history):
    # 旧批次的卡片没有网盘交付证据，只迁移能核对价格和发货说明的商品详情。
    for (uid,) in conn.execute('SELECT uid FROM products UNION SELECT uid FROM heat_boards').fetchall():
        pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
        opts=options(conn,uid,{**DEFAULT,**(json.loads(pref[0]) if pref else {})})
        for row in conn.execute('SELECT items FROM heat_boards WHERE uid=?',(uid,)):
            for item in json.loads(row[0]):
                at=item.get('detail_checked_at')
                evidence=eligible_evidence(item,opts)
                if evidence and type(at) is int and at>0 and not item.get('detail_reused'):
                    conn.execute('INSERT OR IGNORE INTO products(uid,item,body,imported) VALUES(?,?,?,0)',
                                 (uid,item['item_id'],json.dumps(item,ensure_ascii=False)))
                    record(conn,uid,item,at,'既有核验',evidence)
        # 游标按不可变商品 ID 前进；删除不合格行不会跳过下一件商品。
        keys=conn.execute('SELECT item FROM products WHERE uid=? ORDER BY item',(uid,)).fetchall()
        for (key,) in keys:
            item=json.loads(conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,key)).fetchone()[0])
            at=item.get('detail_checked_at')
            evidence=eligible_evidence(item,opts)
            if not evidence:
                discard(conn,uid,key,protected_history)
            elif type(at) is int and at>0 and not item.get('detail_reused'):
                record(conn,uid,item,at,'既有核验',evidence)
    # 没有详情且没有人工观察关系的旧推荐卡片不再参与统计。
    for table in ('heat_samples','heat_materials','heat_entities'):
        conn.execute(f"""DELETE FROM {table} AS src WHERE NOT EXISTS
            (SELECT 1 FROM products p WHERE p.uid=src.uid AND p.item=src.item) AND NOT EXISTS
            (SELECT 1 FROM heat_entities e WHERE e.uid=src.uid AND e.item=src.item AND e.watched=1)""")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='recommendation_cards'").fetchone():
        conn.execute("""INSERT OR REPLACE INTO sample_status SELECT uid,max(seen) FROM recommendation_cards
            WHERE home=1 GROUP BY uid""")
    conn.execute('DROP TABLE IF EXISTS sample_runs')
    conn.execute('DROP TABLE IF EXISTS recommendation_cards')
    conn.execute('DROP TABLE IF EXISTS heat_candidates')
    conn.execute('DELETE FROM heat_boards')
    conn.execute("UPDATE jobs SET candidate_json=NULL,web_results=NULL,check_result=NULL WHERE kind IN ('sample','search','verify')")


def history(conn,uid,page):
    if type(page) is not int or page<1:
        raise ValueError('请选择有效的历史记录页码')
    total=conn.execute('SELECT count(*) FROM sample_visible_history WHERE uid=? AND current=0',(uid,)).fetchone()[0]
    pages=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(page,pages)
    rows=conn.execute("""SELECT h.item,h.at,h.body,p.body metadata,
        CASE WHEN p.item IS NULL THEN nullif(h.first_seen,0) ELSE p.collected_at END collected_at FROM sample_visible_history h
        LEFT JOIN products p ON p.uid=h.uid AND p.item=h.item WHERE h.uid=? AND h.current=0
        ORDER BY collected_at DESC,h.item LIMIT ? OFFSET ?""",(uid,PAGE_SIZE,(page-1)*PAGE_SIZE))
    items=[]
    for row in rows:
        # 指标来自最近归档，采集时间来自首次入库，元数据只补齐同用户缓存。
        product=json.loads(row['metadata']) if row['metadata'] else {}
        metadata={key:product[key] for key in ('images','seller','seller_url','url','category') if key in product}
        items.append({**metadata,**json.loads(row['body']),'item_id':row['item'],
                      'at':row['at'],'collected_at':row['collected_at']})
    return dict(items=items,total=total,page=page,pages=pages)
