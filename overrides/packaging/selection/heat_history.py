"""按用户和商品保存实际观测的闲鱼热度，分别比较每个指标。"""
import json
import time
from collections import defaultdict

import directions
import sample_board
from market import DEFAULT, HEAT_METRICS, ITEM, card_wants, file_evidence

HOUR = 3600
DAY = 24 * HOUR
LIMIT = 20
TIMES = (9, 12, 15, 18)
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
CREATE TABLE IF NOT EXISTS heat_tracking(uid INTEGER PRIMARY KEY,enabled INTEGER NOT NULL,changed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS heat_reviewed(uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS heat_attempts(
 uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER,state TEXT NOT NULL, PRIMARY KEY(uid,item));
CREATE TABLE IF NOT EXISTS heat_watch_exclusions(
 uid INTEGER NOT NULL,item TEXT NOT NULL,reason TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(uid,item));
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
        available = int((source=='import' or bool(file_evidence(item))) and item.get('status') in ('在线','在售'))
        counts = tuple(exact(item.get(k)) for k in HEAT_METRICS)
        if not available and source!='import':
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

def recover_saved_samples(conn, now):
    # 旧版导入可能只保存详情。按真实观测时间恢复快照，已有同秒指标优先，入库时间不参与计算。
    snapshots = conn.execute("""SELECT p.uid,p.item,p.body,json_extract(p.body,'$.detail_checked_at') AS at,
        p.imported FROM products p WHERE p.imported=1 OR EXISTS(
            SELECT 1 FROM collection_history h WHERE h.uid=p.uid AND h.item=p.item)
        UNION ALL SELECT h.uid,h.item,h.body,h.at,coalesce(p.imported,0) FROM collection_history h
        LEFT JOIN products p ON p.uid=h.uid AND p.item=h.item""").fetchall()
    for row in snapshots:
        detail = json.loads(row['body'])
        at = row['at']
        if (type(at) is not int or not now-30*DAY <= at <= now or detail.get('detail_reused')
                or detail.get('item_id') != row['item']):
            continue
        counts = tuple(exact(detail.get(metric)) for metric in HEAT_METRICS)
        if not any(value is not None for value in counts):
            continue
        conn.execute("""INSERT INTO heat_samples VALUES(?,?,?,?,?,?,?) ON CONFLICT(uid,item,at) DO UPDATE SET
            want_count=coalesce(heat_samples.want_count,excluded.want_count),
            collect_count=coalesce(heat_samples.collect_count,excluded.collect_count),
            browse_count=coalesce(heat_samples.browse_count,excluded.browse_count)""",
            (row['uid'],row['item'],at,*counts,'import' if row['imported'] else 'detail'))

def migrate_reviews(conn):
    # 旧版可能把空详情作为成功。只有同一秒有真实读数才能继承成功时间。
    conn.execute("""INSERT OR IGNORE INTO heat_attempts
        SELECT r.uid,r.item,r.at,CASE
          WHEN coalesce(s.want_count,s.collect_count,s.browse_count) IS NULL THEN 'missing'
          WHEN s.want_count IS NULL OR s.collect_count IS NULL OR s.browse_count IS NULL THEN 'partial'
          ELSE 'complete' END
        FROM heat_reviewed r LEFT JOIN heat_samples s USING(uid,item,at)""")
    conn.execute("""DELETE FROM heat_reviewed AS r WHERE EXISTS(
        SELECT 1 FROM heat_attempts a WHERE a.uid=r.uid AND a.item=r.item AND a.at=r.at AND a.state='missing')""")


def change_order(change, days):
    # 短时间样本只在相同跨度内比较增量，避免把刚导入的读数当作整日增长。
    if not change:
        return (2,0,0)
    span = change['to']-change['from']
    if abs(span-days*DAY)<=TOLERANCE:
        return (0,0,-change['delta'])
    return (1,-(span // HOUR),-change['delta'])


def set_enabled(conn, uid, enabled, now):
    if type(enabled) is not bool:
        raise ValueError('复查状态无效')
    current = conn.execute('SELECT enabled FROM heat_tracking WHERE uid=?',(uid,)).fetchone()
    if enabled and current is None and not watched(conn,uid):
        # 初次启用只从实际样本榜选取，人工选择的名单优先。
        pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
        defaults={**DEFAULT,**(json.loads(pref[0]) if pref else {})}
        opts=sample_board.options(conn,uid,defaults)
        for page in range(1,(LIMIT+sample_board.PAGE_SIZE-1)//sample_board.PAGE_SIZE+1):
            for item in sample_board.board(conn,uid,opts,page)['items']:
                watch(conn,uid,item['item_id'],True,automatic=True,now=now)
    conn.execute("""INSERT INTO heat_tracking VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE
        SET enabled=excluded.enabled, changed=excluded.changed WHERE enabled!=excluded.enabled""",
        (uid,int(enabled),now))

def watched(conn, uid):
    return [row[0] for row in conn.execute('SELECT item FROM heat_entities WHERE uid=? AND watched=1 ORDER BY item',(uid,))]

def watch_priority(conn, uid, key, now):
    # 只使用本地真实快照，缺七天基准时按累计热度比较，ID 保证同分结果稳定。
    entity=conn.execute('SELECT available FROM heat_entities WHERE uid=? AND item=?',(uid,key)).fetchone()
    samples=conn.execute('SELECT * FROM heat_samples WHERE uid=? AND item=? AND at>=? ORDER BY at',
                         (uid,key,now-9*DAY)).fetchall()
    changes=values(samples,7,now) if samples and entity[0] else {}
    product=conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,key)).fetchone()
    counts=json.loads(product[0]) if product else {}
    if samples:
        counts.update({metric:samples[-1][metric] for metric in HEAT_METRICS if samples[-1][metric] is not None})
    return (entity[0],*(changes.get(metric,{}).get('delta',0) for metric in HEAT_METRICS),
            *(exact(counts.get(metric)) if exact(counts.get(metric)) is not None else -1 for metric in HEAT_METRICS),key)


def watch(conn, uid, key, selected, automatic=False, now=None):
    if type(selected) is not bool or not isinstance(key,str) or not ITEM.fullmatch(key):
        raise ValueError('请选择有效的观察商品')
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    now=int(time.time()) if now is None else now
    if selected:
        excluded=conn.execute('SELECT 1 FROM heat_watch_exclusions WHERE uid=? AND item=?',(uid,key)).fetchone()
        if automatic and excluded:
            return False
        if not conn.execute('SELECT 1 FROM heat_entities WHERE uid=? AND item=?',(uid,key)).fetchone():
            row = conn.execute('SELECT body,imported FROM products WHERE uid=? AND item=?',(uid,key)).fetchone()
            item = json.loads(row[0]) if row else {}
            # 分享导入代表用户明确关注，可先观察；参与升温仍须通过网盘交付核验。
            if not item.get('title') or not (file_evidence(item) or (row and row[1])):
                if automatic:
                    return False
                raise ValueError('请选择已识别的虚拟商品')
            conn.execute('INSERT INTO heat_entities(uid,item,title,seller,seller_id,category) VALUES(?,?,?,?,?,?)',
                         (uid,key,item['title'][:280],item.get('seller'),item.get('seller_id'),item.get('category')))
        keys = watched(conn,uid)
        if key not in keys and len(keys)>=LIMIT:
            weakest=min(keys,key=lambda candidate:watch_priority(conn,uid,candidate,now))
            conn.execute('UPDATE heat_entities SET watched=0 WHERE uid=? AND item=?',(uid,weakest))
            conn.execute('INSERT OR REPLACE INTO heat_watch_exclusions VALUES(?,?,?,?)',(uid,weakest,'evicted',now))
        conn.execute('DELETE FROM heat_watch_exclusions WHERE uid=? AND item=?',(uid,key))
    else:
        conn.execute('INSERT OR REPLACE INTO heat_watch_exclusions VALUES(?,?,?,?)',(uid,key,'manual',now))
    conn.execute('UPDATE heat_entities SET watched=? WHERE uid=? AND item=?',(int(selected),uid,key))
    return True


def due(conn, now):
    # 服务恢复后，可在当次预定时间后一小时内补入队；slot 由数据库唯一约束去重。
    if now.hour not in TIMES:
        return []
    at = now.replace(minute=0, second=0, microsecond=0)
    slot = 'heat '+at.strftime('%Y-%m-%d %H:%M')
    return [(row[0],slot) for row in conn.execute("""SELECT uid FROM heat_tracking t WHERE enabled=1 AND changed<=?
        AND (EXISTS(SELECT 1 FROM collection_history h WHERE h.uid=t.uid)
             OR EXISTS(SELECT 1 FROM products p WHERE p.uid=t.uid AND p.imported=1)
            )
        AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.uid=t.uid AND j.kind='review_heat' AND j.state IN ('queued','running'))
        AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.uid=t.uid AND j.slot=?)""",(int(at.timestamp()),slot))]

def recent_samples(conn, uid, now):
    """历史淘汰和近期升温共用一次按观测时间排序的窗口查询。"""
    by_item = defaultdict(list)
    for row in conn.execute('SELECT * FROM heat_samples WHERE uid=? AND at>=? ORDER BY at',(uid,now-9*DAY)):
        by_item[row['item']].append(row)
    return by_item


def values(samples, days, now):
    latest = samples[-1]
    at = latest['at']
    target = at-days*DAY
    result = {}
    for metric in HEAT_METRICS:
        previous = min((r for r in samples if r[metric] is not None and abs(r['at']-target)<=TOLERANCE and r['at']<at),
                       key=lambda r: (abs(r['at']-target),-r['at']), default=None)
        if previous is None:
            # 窗口内已有两次真实读数即可比较，新导入使用首次有效值并返回实际起止时间。
            previous = next((r for r in samples if r[metric] is not None and target<=r['at']<at),None)
        if latest[metric] is not None and now-at<=FRESH and previous is not None:
            result[metric] = {'delta':latest[metric]-previous[metric],'from':previous['at'],'to':at}
    return result

def retention_signal(samples, now):
    """按实测净增保留商品。返回值越小越先淘汰，末次归档时间只用于同分。"""
    if not samples or samples[-1]['at'] < now - 7*DAY:
        return (1,)  # 超过一周没有读数，不把过期热度当作本周增长。

    changes = {days: values(samples, days, now) for days in WINDOWS}
    # 保留每项指标各窗口的最高正增量，同分优先近期反弹。重叠区间不累加、不折算。
    gains = []
    for metric in HEAT_METRICS:
        deltas = [changes[d][metric]['delta'] if metric in changes[d] else None for d in WINDOWS]
        positives = [max(0, delta) if delta is not None else 0 for delta in deltas]
        gains.append((max(positives), *positives))
    if any(peak > 0 for peak, *_ in gains):
        return (4, *gains)

    # 只有真实跨度接近七天、想要没有增长，且各窗口都无正增长，才认定长期低迷。
    weekly = changes[7].get('want_count')
    if weekly and abs(weekly['to'] - weekly['from'] - 7*DAY) <= TOLERANCE:
        return (2, weekly['delta'])
    return (3,)  # 缺少近期可比样本或仅有短期变化，留待复查。


def prune_samples(conn, uid, cutoff):
    # 普通快照保留三十天。每项指标另保留入库后首个有效值和最后一次实测，随商品一起清理。
    conn.execute("""WITH anchors AS (
        SELECT s.item, min(s.at) FILTER(WHERE s.want_count IS NOT NULL) AS w,
            min(s.at) FILTER(WHERE s.collect_count IS NOT NULL) AS c,
            min(s.at) FILTER(WHERE s.browse_count IS NOT NULL) AS b, max(s.at) AS last
        FROM heat_samples s LEFT JOIN products p USING(uid,item)
        LEFT JOIN collection_history h USING(uid,item)
        WHERE s.uid=?1 AND s.at>=coalesce(p.collected_at,nullif(h.first_seen,0))
        GROUP BY s.item)
        DELETE FROM heat_samples AS s WHERE s.uid=?1 AND s.at<?2 AND NOT EXISTS
          (SELECT 1 FROM anchors a WHERE a.item=s.item AND s.at IN (a.w,a.c,a.b,a.last))""",
        (uid,cutoff))


def entry_window(conn, uid, now, entities, visible, metric, rank_growth=None):
    # 与固定窗口共享商品元数据。每项从入库后第一次有效实测起算，缺失值不能当成零。
    known = {e['item']:e for e in entities if e['collected_at']}
    first, latest = {}, {}
    for sample in conn.execute("""SELECT item,at,want_count,collect_count,browse_count
            FROM heat_samples WHERE uid=? AND at<=? ORDER BY item,at""",(uid,now)):
        key = sample['item']
        if key not in known or sample['at'] < known[key]['collected_at']:
            continue
        latest[key] = sample
        start = first.setdefault(key,{})
        for name in HEAT_METRICS:
            if name not in start and sample[name] is not None:
                start[name] = sample
    rows = []
    for e in entities:
        key = e['item']
        end = latest.get(key)
        change = {}
        row = dict(item=key,change=change)
        if end is not None:
            row.update(at=end['at'],counts={name:end[name] for name in HEAT_METRICS})
            for name, start in first[key].items():
                if e['available'] and end[name] is not None and start['at'] < end['at']:
                    change[name] = {'from':start['at'],'to':end['at'],'delta':end[name]-start[name]}
        rows.append(row)
    # 按实测净增生成基础顺序，缺失基线放在末尾。观察视图保留这份原始数组。
    rows.sort(key=lambda r:(metric not in r['change'],-r['change'].get(metric,{}).get('delta',0),r['item']))
    listed = [r for r in rows if r['item'] in visible]
    if rank_growth:
        listed = rank_growth(listed, None)
    counts = dict(total=len(listed),comparable=sum(metric in r['change'] for r in listed),
                  rising=sum(r['change'].get(metric,{}).get('delta',0)>0 for r in listed))
    return rows, [r['item'] for r in listed], counts


def state(conn, uid, now, lower="0", upper="5", metric="want_count", *, series=None, rank_growth=None):
    entities = conn.execute("""SELECT e.*,coalesce(m.price,json_extract(p.body,'$.price')) AS price,
        coalesce(m.evidence,json_extract(p.body,'$.description')) AS evidence,p.item AS stored,p.body AS detail,p.imported,
        CASE WHEN p.item IS NULL THEN nullif(h.first_seen,0) ELSE p.collected_at END collected_at,h.item AS historical FROM heat_entities e
        LEFT JOIN heat_materials m ON m.uid=e.uid AND m.item=e.item
        LEFT JOIN products p ON p.uid=e.uid AND p.item=e.item
        LEFT JOIN sample_visible_history h ON h.uid=e.uid AND h.item=e.item WHERE e.uid=?
        AND NOT EXISTS(SELECT 1 FROM selection_removed x WHERE x.uid=e.uid AND x.item=e.item)""",(uid,)).fetchall()
    # 早期导入或无热度的归档可能还没有观测实体，按用户和商品补齐展示行。
    entities.extend(conn.execute("""SELECT p.item,json_extract(p.body,'$.title') AS title,
        json_extract(p.body,'$.seller') AS seller,json_extract(p.body,'$.seller_id') AS seller_id,
        json_extract(p.body,'$.category') AS category,json_extract(p.body,'$.price') AS price,
        json_extract(h.body,'$.file_evidence') AS evidence,1 AS available,p.item AS stored,p.body AS detail,
        p.imported,p.collected_at,h.item AS historical FROM products p LEFT JOIN sample_visible_history h ON p.uid=h.uid AND p.item=h.item
        WHERE p.uid=? AND (p.imported=1 OR h.item IS NOT NULL)
          AND NOT EXISTS(SELECT 1 FROM heat_entities e WHERE e.uid=p.uid AND e.item=p.item)""",(uid,)))
    by_item = series if series is not None else recent_samples(conn, uid, now)
    eligible={e['item'] for e in entities if e['historical']}
    visible=eligible.union(e['item'] for e in entities if e['imported'])
    progress = {row['item']:dict(row) for row in conn.execute('''SELECT a.item,a.at AS attempted,
        a.state AS result,r.at AS recorded FROM heat_attempts a LEFT JOIN heat_reviewed r USING(uid,item)
        WHERE a.uid=?''',(uid,)) if row['item'] in visible}
    windows = {}
    history_ids = {}
    rising_windows = {}
    window_counts = {}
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
            # 首次入库时间独立于指标观测时间，后续复查只推进后者。
            detail=json.loads(e['detail']) if e['detail'] else {}
            metadata={key:detail[key] for key in ('images','url','seller_url') if key in detail}
            rows.append(dict(item=e['item'],title=e['title'],seller=e['seller'],category=e['category'],
                             price=e['price'],file_evidence=file_evidence(detail) if e['imported'] else e['evidence'],**metadata,
                             collected_at=e['collected_at'],at=latest['at'] if latest else detail.get('detail_checked_at'),samples=len(samples),available=bool(e['available']),
                             change=change,counts={k:latest[k] for k in HEAT_METRICS} if latest else
                             {k:exact(detail.get(k)) for k in HEAT_METRICS} if e['imported'] else {}))
        def order(row):
            return tuple(change_order(row['change'].get(k),days)
                         for k in HEAT_METRICS)+(-(row['at'] or 0),row['item'])
        rows.sort(key=order)
        windows[str(days)] = [dict(r,rising_sellers=len(sellers[r['category']])) for r in rows]
        historical=[row for row in rows if row['item'] in visible]
        historical.sort(key=lambda row:change_order(row['change'].get(metric),days))
        if rank_growth:
            historical = rank_growth(historical, days)
        history_ids[str(days)]=[row['item'] for row in historical]
        # 老版本页面仍消费正增长列表，新版用 ID 引用共享快照。
        rising_windows[str(days)]=[dict(row,rising_sellers=len(sellers[row['category']])) for row in historical
                                  if row['item'] in eligible and row['change'].get(metric,{}).get('delta',0)>0]
        window_counts[str(days)]=dict(total=len(historical),comparable=sum(metric in row['change'] for row in historical),
                                     rising=sum(row['change'].get(metric,{}).get('delta',0)>0 for row in historical))
    entry_rows, history_ids['entry'], window_counts['entry'] = entry_window(conn,uid,now,entities,visible,metric,rank_growth)
    cfg = conn.execute('SELECT enabled FROM heat_tracking WHERE uid=?',(uid,)).fetchone()
    last = conn.execute("SELECT state,message,created,json_extract(args,'$.pause_requested') AS pause_requested FROM jobs WHERE uid=? AND kind='review_heat' ORDER BY id DESC LIMIT 1",(uid,)).fetchone()
    return dict(enabled=bool(cfg and cfg[0]),watched=watched(conn,uid),watch_limit=LIMIT,windows=windows,entry_rows=entry_rows,history_ids=history_ids,rising_windows=rising_windows,window_counts=window_counts,metric=metric,directions=directions.board(materials,lower,upper),
                review_count=conn.execute("""SELECT count(*) FROM (SELECT item FROM sample_visible_history WHERE uid=?
                    UNION SELECT item FROM products WHERE uid=?1 AND imported=1)""",(uid,)).fetchone()[0],
                progress=progress, pending=sum(r['result']!='complete' for r in progress.values()),
                review=dict(last) if last is not None else None)
