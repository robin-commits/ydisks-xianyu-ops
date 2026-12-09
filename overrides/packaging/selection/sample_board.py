"""从账号实际看到的推荐卡片和已核验详情生成样本榜，按用户和商品去重。"""
import heapq
import json
import re
from market import DEFAULT, HEAT_METRICS, cloud_delivery_evidence, direct_id, file_evidence, within_price

SCHEMA = """
CREATE TABLE IF NOT EXISTS sample_holds(uid INTEGER PRIMARY KEY,reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample_preferences(uid INTEGER PRIMARY KEY,options TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample_status(uid INTEGER PRIMARY KEY,seen INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS collection_history(
 uid INTEGER NOT NULL,item TEXT NOT NULL,at INTEGER NOT NULL,body TEXT NOT NULL, PRIMARY KEY(uid,item));
CREATE INDEX IF NOT EXISTS collection_history_recent ON collection_history(uid,at DESC,item);
"""
DETAIL_LIMIT = 3
PAGE_SIZE = 10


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
        previous=cards.get(key)
        if previous is None or (bool(card['price']),len(title))>(bool(previous['price']),len(previous['title'])):
            cards[key]=card
    return list(cards.values())


def next_details(conn,uid,cards,opts):
    # 首页卡片只在本轮内使用。优先核验有交付线索且尚未采到的商品。
    choices=[]
    for card in cards:
        if card.get('price') and not within_price(card,opts):
            continue
        row=conn.execute('SELECT at FROM collection_history WHERE uid=? AND item=?',(uid,card['item_id'])).fetchone()
        clue=0 if cloud_delivery_evidence(card) else 1 if file_evidence(card) else 2
        choices.append((clue,row[0] if row else 0,card['item_id']))
    return [key for _,_,key in heapq.nsmallest(DETAIL_LIMIT,choices)]


def options(conn,uid,defaults):
    row=conn.execute('SELECT options FROM sample_preferences WHERE uid=?',(uid,)).fetchone()
    return json.loads(row[0]) if row else defaults


def eligible_evidence(item, opts):
    if item.get('status') in ('在线','在售') and item.get('price_kind')=='fixed' and within_price(item,opts):
        return cloud_delivery_evidence(item)


def board(conn,uid,opts,page=1):
    if type(page) is not int or page<1:
        raise ValueError('页码必须是大于零的整数')
    products=conn.execute('SELECT count(*) FROM products WHERE uid=?',(uid,)).fetchone()[0]
    page=min(page,max(1,(products+PAGE_SIZE-1)//PAGE_SIZE))
    eligible=missing=0
    keys=[opts['sort'],*(m for m in HEAT_METRICS if m!=opts['sort'])]
    def scored():
        nonlocal eligible,missing
        for row in conn.execute("""SELECT p.body,coalesce(e.available,1) available FROM products p
                LEFT JOIN heat_entities e ON e.uid=p.uid AND e.item=p.item WHERE p.uid=?""",(uid,)):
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
            score=tuple(-item[k] if type(item.get(k)) is int else 1 for k in keys)
            # 排序堆只保留指标和商品 ID，完整描述与图片仅为当前页读取。
            yield (*score,item['item_id']),evidence
    top=heapq.nsmallest(page*PAGE_SIZE,scored(),key=lambda entry:entry[0])
    pages=max(1,(eligible-missing+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(page,pages)
    items=[]
    for score,evidence in top[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
        row=conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,score[-1])).fetchone()
        items.append(dict(json.loads(row[0]),file_evidence=evidence))
    seen=conn.execute('SELECT max(seen) FROM sample_status WHERE uid=?',(uid,)).fetchone()[0]
    return dict(sort=opts['sort'],minimum=opts['minimum'],maximum=opts['maximum'],total=eligible,checked=eligible,eligible=eligible,missing=missing,captured=seen,page=page,page_size=PAGE_SIZE,pages=pages,items=items)

def record(conn,uid,item,at,source,evidence):
    fields=('item_id','title','price',*HEAT_METRICS)
    body={key:item.get(key) for key in fields}
    body.update(file_evidence=evidence,source=source)
    conn.execute("""INSERT INTO collection_history(uid,item,at,body) VALUES(?,?,?,?)
        ON CONFLICT(uid,item) DO UPDATE SET at=excluded.at,body=excluded.body
        WHERE excluded.at>=collection_history.at""",(uid,item['item_id'],at,json.dumps(body,ensure_ascii=False)))


def discard(conn,uid,key):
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


def migrate(conn):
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
                discard(conn,uid,key)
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
    total=conn.execute('SELECT count(*) FROM collection_history WHERE uid=?',(uid,)).fetchone()[0]
    pages=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(page,pages)
    rows=conn.execute("""SELECT at,body FROM collection_history WHERE uid=?
        ORDER BY at DESC,item LIMIT ? OFFSET ?""",(uid,PAGE_SIZE,(page-1)*PAGE_SIZE))
    return dict(items=[dict(json.loads(r['body']),at=r['at']) for r in rows],total=total,page=page,pages=pages)
