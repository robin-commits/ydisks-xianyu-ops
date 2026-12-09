"""从账号实际看到的推荐卡片和已核验详情生成样本榜，按用户和商品去重。"""
import heapq
import json
import re
from market import HEAT_METRICS, cloud_delivery_evidence, direct_id, file_evidence, within_price

SCHEMA = """
CREATE TABLE IF NOT EXISTS sample_holds(uid INTEGER PRIMARY KEY,reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample_preferences(uid INTEGER PRIMARY KEY,options TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recommendation_cards(
 uid INTEGER NOT NULL,item TEXT NOT NULL,title TEXT NOT NULL,price TEXT,seen INTEGER NOT NULL,
 attempted INTEGER NOT NULL DEFAULT 0,home INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(uid,item));
"""
DETAIL_LIMIT = 3
PAGE_SIZE = 10


def seed_history(conn):
    # 利用以前实际读过的推荐或搜索卡片补详情，保留原观测时间；不会向闲鱼提交旧搜索词。
    conn.execute("""INSERT OR IGNORE INTO recommendation_cards(uid,item,title,price,seen,home)
        SELECT e.uid,e.item,e.title,m.price,max(h.at),0 FROM heat_entities e
        JOIN heat_samples h ON h.uid=e.uid AND h.item=e.item AND h.source='card'
        LEFT JOIN heat_materials m ON m.uid=e.uid AND m.item=e.item
        WHERE e.available=1 GROUP BY e.uid,e.item""")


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


def remember(conn,uid,cards,now):
    for card in cards:
        conn.execute("""INSERT INTO recommendation_cards(uid,item,title,price,seen) VALUES(?,?,?,?,?)
            ON CONFLICT(uid,item) DO UPDATE SET title=coalesce(nullif(excluded.title,''),title),
            price=coalesce(nullif(excluded.price,''),price),seen=excluded.seen,home=1""",
            (uid,card['item_id'],card['title'],card['price'],now))


def next_details(conn,uid,opts,now):
    # 只从近期看到且缺少详情的卡片补读。明确提到网盘、文件的卡片优先，未知价允许核验。
    rows=conn.execute("""SELECT c.item,c.title,c.price,c.seen,c.attempted FROM recommendation_cards c
        WHERE c.uid=? AND c.seen>=? AND c.attempted<? AND NOT EXISTS
        (SELECT 1 FROM products p WHERE p.uid=c.uid AND p.item=c.item)""",(uid,now-7*86400,now-86400))
    choices=[]
    for row in rows:
        card=dict(row)
        if card['price'] and not within_price(card,opts):
            continue
        priority=(0 if cloud_delivery_evidence(card) else 1 if file_evidence(card) else 2,
                  0 if card['price'] else 1,card['attempted'],-card['seen'],card['item'])
        choices.append(priority)
    return [choice[-1] for choice in heapq.nsmallest(DETAIL_LIMIT,choices)]


def options(conn,uid,defaults):
    row=conn.execute('SELECT options FROM sample_preferences WHERE uid=?',(uid,)).fetchone()
    return json.loads(row[0]) if row else defaults


def board(conn,uid,opts,page=1):
    if type(page) is not int or page<1:
        raise ValueError('页码必须是大于零的整数')
    products=conn.execute('SELECT count(*) FROM products WHERE uid=?',(uid,)).fetchone()[0]
    page=min(page,max(1,(products+PAGE_SIZE-1)//PAGE_SIZE))
    total=conn.execute("""SELECT count(*) FROM (SELECT item FROM recommendation_cards WHERE uid=?
        UNION SELECT item FROM products WHERE uid=? UNION SELECT item FROM heat_entities WHERE uid=?)""",(uid,uid,uid)).fetchone()[0]
    checked=eligible=missing=0
    keys=[opts['sort'],*(m for m in HEAT_METRICS if m!=opts['sort'])]
    def scored():
        nonlocal checked,eligible,missing
        for row in conn.execute("""SELECT p.body,coalesce(e.available,1) available FROM products p
                LEFT JOIN heat_entities e ON e.uid=p.uid AND e.item=p.item WHERE p.uid=?""",(uid,)):
            item=json.loads(row['body'])
            checked+=1
            if not row['available'] or item.get('status') not in ('在线','在售') or item.get('price_kind')!='fixed' or not within_price(item,opts):
                continue
            evidence=cloud_delivery_evidence(item)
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
    seen=conn.execute('SELECT max(seen) FROM recommendation_cards WHERE uid=? AND home=1',(uid,)).fetchone()[0]
    return dict(sort=opts['sort'],minimum=opts['minimum'],maximum=opts['maximum'],total=total,checked=checked,eligible=eligible,missing=missing,captured=seen,page=page,page_size=PAGE_SIZE,pages=pages,items=items)
