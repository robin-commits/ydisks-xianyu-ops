"""按用户和商品保存实际观测的闲鱼热度，分别比较每个指标。"""
import json
from collections import defaultdict

import directions
import sample_board
from market import DEFAULT, HEAT_METRICS, ITEM, card_wants, file_evidence

HOUR = 3600
DAY = 24 * HOUR
LIMIT = 10
TIMES = (9, 21)
WINDOWS = (1, 3, 7)
TOLERANCE = 2 * HOUR
FRESH = 18 * HOUR
SCHEMA = """
CREATE TABLE IF NOT EXISTS heat_entities(
 uid INTEGER NOT NULL,item TEXT NOT NULL,title TEXT NOT NULL,seller TEXT,seller_id TEXT,category TEXT,
 available INTEGER NOT NULL DEFAULT 1,watched INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS heat_materials(uid INTEGER NOT NULL,item TEXT NOT NULL,price TEXT,evidence TEXT,
 PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS heat_samples(
 uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,
 want_count INTEGER,collect_count INTEGER,browse_count INTEGER,source TEXT NOT NULL,
 PRIMARY KEY(uid,item,at));
CREATE INDEX IF NOT EXISTS heat_samples_recent ON heat_samples(uid,at,item);
CREATE TABLE IF NOT EXISTS heat_candidates(uid INTEGER NOT NULL,item TEXT NOT NULL,PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS heat_tracking(uid INTEGER PRIMARY KEY,enabled INTEGER NOT NULL,changed INTEGER NOT NULL);
"""

def exact(value):
    return value if type(value) is int and value >= 0 else None

def observe(conn, uid, item, at, source):
    key = item.get('item_id', '')
    if not isinstance(key, str) or not ITEM.fullmatch(key) or not item.get('title'):
        return
    if source == 'card':
        if not file_evidence(item):
            return
        counts = (exact(card_wants(item)), None, None)
        available = None
    else:
        available = int(bool(file_evidence(item)) and item.get('status') in ('在线','在售'))
        counts = tuple(exact(item.get(k)) for k in HEAT_METRICS)
        if not available:
            conn.execute('UPDATE heat_entities SET available=0 WHERE uid=? AND item=?',(uid,key))
            return
    if item.get('price') is not None:
        conn.execute("""INSERT INTO heat_materials VALUES(?,?,?,?) ON CONFLICT(uid,item) DO UPDATE SET
            price=excluded.price,evidence=excluded.evidence""", (uid,key,str(item['price']),file_evidence(item)))
    if not any(v is not None for v in counts):
        return
    conn.execute("""INSERT INTO heat_entities(uid,item,title,seller,seller_id,category,available)
        VALUES(?,?,?,?,?,?,coalesce(?,1)) ON CONFLICT(uid,item) DO UPDATE SET
        title=excluded.title,seller=coalesce(excluded.seller,heat_entities.seller),
        seller_id=coalesce(excluded.seller_id,heat_entities.seller_id),
        category=coalesce(excluded.category,heat_entities.category),available=coalesce(?,heat_entities.available)""",
        (uid,key,item['title'][:280],item.get('seller') or item.get('seller_nick'),item.get('seller_id'),
         item.get('category') or None,available,available))
    conn.execute("""INSERT INTO heat_samples VALUES(?,?,?,?,?,?,?) ON CONFLICT(uid,item,at) DO UPDATE SET
        want_count=coalesce(excluded.want_count,want_count),collect_count=coalesce(excluded.collect_count,collect_count),
        browse_count=coalesce(excluded.browse_count,browse_count),source=excluded.source""",
        (uid,key,at,*counts,source))
    return True

def migrate(conn, now):
    for uid, body in conn.execute('SELECT uid,body FROM products'):
        detail = json.loads(body)
        at = detail.get('detail_checked_at')
        if type(at) is int and now-30*DAY <= at <= now:
            if detail.get('detail_reused'):
                detail['want_count'] = None
            observe(conn, uid, detail, at, 'legacy')
            if detail.get('detail_reused'):
                conn.execute("UPDATE heat_samples SET want_count=NULL WHERE uid=? AND item=? AND at=? AND source='legacy'",(uid,detail['item_id'],at))

def set_enabled(conn, uid, enabled, now):
    if type(enabled) is not bool:
        raise ValueError('复查状态无效')
    current = conn.execute('SELECT enabled FROM heat_tracking WHERE uid=?',(uid,)).fetchone()
    if enabled and current is None and not watched(conn,uid) and not conn.execute('SELECT 1 FROM heat_candidates WHERE uid=? LIMIT 1',(uid,)).fetchone():
        # 初次启用只从实际样本榜选取，人工选择的名单优先。
        pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
        defaults={**DEFAULT,**(json.loads(pref[0]) if pref else {})}
        opts=sample_board.options(conn,uid,defaults)
        for item in sample_board.board(conn,uid,opts)['items'][:LIMIT]:
            watch(conn,uid,item['item_id'],True)
    conn.execute("""INSERT INTO heat_tracking VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE
        SET enabled=excluded.enabled, changed=excluded.changed WHERE enabled!=excluded.enabled""",
        (uid,int(enabled),now))

def watched(conn, uid):
    return [row[0] for row in conn.execute('SELECT item FROM heat_entities WHERE uid=? AND watched=1 ORDER BY item',(uid,))]

def candidate_page(conn, uid, page):
    if type(page) is not int or page<1:
        raise ValueError('请选择有效的候选页码')
    total=conn.execute('SELECT count(*) FROM heat_candidates WHERE uid=?',(uid,)).fetchone()[0]
    page=min(page,max(1,(total+9)//10))
    rows=conn.execute("""SELECT c.item,e.title FROM heat_candidates c
        JOIN heat_entities e ON c.uid=e.uid AND c.item=e.item WHERE c.uid=? ORDER BY c.rowid DESC
        LIMIT 10 OFFSET ?""",(uid,(page-1)*10))
    return dict(items=[dict(row) for row in rows],page=page,total=total)


def watch(conn, uid, key, selected):
    if type(selected) is not bool or not isinstance(key,str) or not ITEM.fullmatch(key):
        raise ValueError('请选择有效的观察商品')
    if selected:
        if not conn.execute('SELECT 1 FROM heat_entities WHERE uid=? AND item=?',(uid,key)).fetchone():
            row = conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,key)).fetchone()
            item = json.loads(row[0]) if row else {}
            if not file_evidence(item) or not item.get('title'):
                raise ValueError('请选择已识别的虚拟商品')
            conn.execute('INSERT INTO heat_entities(uid,item,title,seller,seller_id,category) VALUES(?,?,?,?,?,?)',
                         (uid,key,item['title'][:280],item.get('seller'),item.get('seller_id'),item.get('category')))
        keys = watched(conn,uid)
        if key in keys or conn.execute('SELECT 1 FROM heat_candidates WHERE uid=? AND item=?',(uid,key)).fetchone():
            return
        if len(keys)>=LIMIT:
            conn.execute('INSERT INTO heat_candidates VALUES(?,?)',(uid,key))
            return
    else:
        conn.execute('DELETE FROM heat_candidates WHERE uid=? AND item=?',(uid,key))
    conn.execute('UPDATE heat_entities SET watched=? WHERE uid=? AND item=?',(int(selected),uid,key))


def prioritize(conn, uid, key, replace):
    # 调用方持有写事务，替换同时更新两个商品，旧商品回到候选。
    if not isinstance(key,str) or not ITEM.fullmatch(key):
        raise ValueError('请选择候选商品')
    keys=watched(conn,uid)
    if key in keys:
        return
    if not conn.execute('SELECT 1 FROM heat_candidates WHERE uid=? AND item=?',(uid,key)).fetchone():
        raise ValueError('候选名单已变化，请刷新')
    if replace is not None and replace not in keys:
        raise ValueError('重点复查名单已变化，请刷新')
    if len(keys)>=LIMIT and replace is None:
        raise ValueError('请选择要换出的重点商品')
    if replace is not None:
        conn.execute('INSERT INTO heat_candidates VALUES(?,?)',(uid,replace))
        conn.execute('UPDATE heat_entities SET watched=0 WHERE uid=? AND item=?',(uid,replace))
    conn.execute('DELETE FROM heat_candidates WHERE uid=? AND item=?',(uid,key))
    conn.execute('UPDATE heat_entities SET watched=1 WHERE uid=? AND item=?',(uid,key))

def due(conn, now):
    # 服务恢复后，可在当次预定时间后一小时内补入队；slot 由数据库唯一约束去重。
    if now.hour not in TIMES:
        return []
    at = now.replace(minute=0, second=0, microsecond=0)
    slot = 'heat '+at.strftime('%Y-%m-%d %H:%M')
    return [(row[0],slot) for row in conn.execute("""SELECT uid FROM heat_tracking t WHERE enabled=1 AND changed<=?
        AND EXISTS(SELECT 1 FROM heat_entities e WHERE e.uid=t.uid AND e.watched=1)
        AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.uid=t.uid AND j.slot=?)""",(int(at.timestamp()),slot))]

def values(samples, days, now):
    latest = samples[-1]
    at = latest['at']
    target = at-days*DAY
    result = {}
    for metric in HEAT_METRICS:
        previous = min((r for r in samples if r[metric] is not None and abs(r['at']-target)<=TOLERANCE),
                       key=lambda r: (abs(r['at']-target),-r['at']), default=None)
        if latest[metric] is not None and now-at<=FRESH and previous is not None:
            result[metric] = {'delta':latest[metric]-previous[metric],'from':previous['at'],'to':at}
    return result

def state(conn, uid, now, lower="0", upper="5", metric="want_count"):
    entities = conn.execute("""SELECT e.*,coalesce(m.price,json_extract(p.body,'$.price')) AS price,
        coalesce(m.evidence,json_extract(p.body,'$.description')) AS evidence,p.item AS stored,p.body AS detail FROM heat_entities e
        LEFT JOIN heat_materials m ON m.uid=e.uid AND m.item=e.item
        LEFT JOIN products p ON p.uid=e.uid AND p.item=e.item WHERE e.uid=? AND (watched=1 OR
        (available=1 AND EXISTS(SELECT 1 FROM heat_samples s WHERE s.uid=e.uid AND s.item=e.item AND s.at>=?)))""",
        (uid,now-FRESH)).fetchall()
    by_item = defaultdict(list)
    for row in conn.execute('SELECT * FROM heat_samples WHERE uid=? AND at>=? ORDER BY at',(uid,now-9*DAY)):
        by_item[row['item']].append(row)
    opts=dict(minimum=lower,maximum=upper,sort=metric)
    eligible=set()
    for entity in entities:
        if entity['available'] and entity['detail']:
            detail=json.loads(entity['detail'])
            if exact(detail.get(metric)) is not None and sample_board.eligible_evidence(detail,opts):
                eligible.add(entity['item'])
    windows = {}
    rising_windows = {}
    materials = []
    for days in WINDOWS:
        rows = []
        sellers = defaultdict(set)
        for e in entities:
            samples = by_item.get(e['item'],[])
            latest = samples[-1] if samples else None
            change = values(samples,days,now) if samples and e['available'] else {}
            if days == 3:
                materials.append((e, change))
            if change.get('want_count',{}).get('delta',0)>0 and e['seller_id'] and e['category']:
                sellers[e['category']].add(e['seller_id'])
            rows.append(dict(item=e['item'],title=e['title'],seller=e['seller'],category=e['category'],
                             at=latest['at'] if latest else None,samples=len(samples),available=bool(e['available']),
                             change=change,counts={k:latest[k] for k in HEAT_METRICS} if latest else {}))
        def order(row):
            return tuple((k not in row['change'],-row['change'].get(k,{}).get('delta',0))
                         for k in HEAT_METRICS)+(-(row['at'] or 0),row['item'])
        rows.sort(key=order)
        watch_ids = set(watched(conn,uid))
        windows[str(days)] = [dict(r,rising_sellers=len(sellers[r['category']])) for i,r in enumerate(rows)
                              if i<50 or r['item'] in watch_ids]
        rising=[row for row in rows if row['item'] in eligible and row['change'].get(metric,{}).get('delta',0)>0]
        rising.sort(key=lambda row:-row['change'][metric]['delta'])
        rising_windows[str(days)]=[dict(row,rising_sellers=len(sellers[row['category']])) for row in rising[:50]]
    cfg = conn.execute('SELECT enabled FROM heat_tracking WHERE uid=?',(uid,)).fetchone()
    last = conn.execute("SELECT state,message,created FROM jobs WHERE uid=? AND kind='review_heat' ORDER BY id DESC LIMIT 1",(uid,)).fetchone()
    saved=candidate_page(conn,uid,1)
    return dict(enabled=bool(cfg and cfg[0]),watched=watched(conn,uid),candidates=saved['items'],candidate_total=saved['total'],windows=windows,rising_windows=rising_windows,metric=metric,directions=directions.board(materials,lower,upper),
                review=dict(last) if last is not None else None)
