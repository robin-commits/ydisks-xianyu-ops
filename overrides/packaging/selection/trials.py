"""按选品来源比较自己的商品上架后指定观察期内记录的付款和已结退款。"""
import json
import sqlite3
from contextlib import closing

from market import HEAT_METRICS, money

SCHEMA = """CREATE TABLE IF NOT EXISTS selection_trials(
 uid INTEGER NOT NULL, item TEXT NOT NULL, target TEXT NOT NULL, batch TEXT NOT NULL,
 source TEXT NOT NULL, cost_cents INTEGER, PRIMARY KEY(uid,item,target), UNIQUE(uid,batch))"""
PERIODS = (1,3,7,30)
SOURCES = ('today','sample','history','imports','trends','materials','global','rising','wanted')


def setup(conn):
    conn.execute(SCHEMA)
    if 'snapshot' not in {r[1] for r in conn.execute('PRAGMA table_info(selection_trials)')}:
        conn.execute('ALTER TABLE selection_trials ADD COLUMN snapshot TEXT')
    # 旧版只登记过部分来源，无法还原的入口和排名保留未知。报告另行核实实际发布结果。
    conn.execute("""INSERT OR IGNORE INTO selection_trials(uid,item,target,batch,source)
        SELECT uid,item,target,batch,'legacy' FROM listings WHERE batch IS NOT NULL""")


def bind(conn, uid, item, target, batch, data):
    product = conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,item)).fetchone()
    if not product:
        raise ValueError('找不到来源商品')
    saved = conn.execute('SELECT batch FROM listings WHERE uid=? AND item=? AND target=?',
                         (uid,item,target)).fetchone()
    if saved:
        return saved[0]
    if conn.execute('SELECT 1 FROM listings WHERE uid=? AND batch=?',(uid,batch)).fetchone():
        raise ValueError('发布批次已经关联其他商品')
    source = data.get('source')
    if source not in SOURCES:
        source = 'legacy'
    rank = data.get('rank')
    product = json.loads(product[0])
    snapshot = {metric:product.get(metric) for metric in HEAT_METRICS}
    snapshot['at'] = product.get('detail_checked_at')
    snapshot['rank'] = rank if type(rank) is int and 0 < rank <= 100000 else None
    conn.execute('INSERT INTO listings VALUES(?,?,?,?)',(uid,item,target,batch))
    conn.execute("""INSERT INTO selection_trials(uid,item,target,batch,source,snapshot)
        VALUES(?,?,?,?,?,?)""",(uid,item,target,batch,source,json.dumps(snapshot)))
    return batch


def cents(raw):
    value = money(raw)*100
    if value != value.to_integral_value():
        raise ValueError('资源成本最多两位小数')
    return int(value)


def save_cost(conn, uid, batch, raw):
    value = None if raw in ('', None) else cents(raw)
    if not conn.execute('UPDATE selection_trials SET cost_cents=? WHERE uid=? AND batch=?',
                        (value,uid,batch)).rowcount:
        raise ValueError('找不到本用户的试卖记录')


def report(conn, uid, database, now, days=7):
    if type(days) is not int or days not in PERIODS:
        raise ValueError('请选择 1、3、7 或 30 天的试卖周期')
    tracked = {r['batch']:r for r in conn.execute('SELECT * FROM selection_trials WHERE uid=?',(uid,))}
    if not tracked:
        return []
    with closing(sqlite3.connect(database, uri=True, timeout=2)) as main:
        main.row_factory = sqlite3.Row
        main.execute("BEGIN")
        published = main.execute("""SELECT b.id,r.cookie_id,r.item_id,r.title,r.price,
             CAST(strftime('%s',r.updated_at) AS INTEGER) AS started
          FROM item_publish_batches b JOIN item_publish_batch_rows r ON r.batch_id=b.id
          JOIN cookies c ON c.id=r.cookie_id AND c.user_id=b.user_id
          WHERE b.user_id=? AND b.total_count=1 AND r.status='success' AND r.item_id<>''
          AND b.id IN (SELECT value FROM json_each(?))
          AND (SELECT count(*) FROM item_publish_batch_rows other WHERE other.batch_id=b.id)=1
          ORDER BY started,b.id""",(uid,json.dumps(list(tracked)))).fetchall()
        rows = []
        attributed = set()
        for p in published:
            trial = tracked[p['id']]
            if trial['target'] != p['cookie_id'] or p['started'] is None:
                continue
            key = (p['cookie_id'],p['item_id'])
            if key in attributed or p['started']>now:
                continue
            attributed.add(key)
            end = p['started']+days*86400
            payments = main.execute("""SELECT o.amount, strftime('%s',o.paid_at) AS paid_at,
                coalesce((SELECT sum(s.cents) FROM seller_refunds s
                          WHERE s.cookie_id=o.cookie_id AND s.order_id=o.order_id),0) AS refunded
              FROM orders o WHERE o.cookie_id=? AND o.item_id=? AND o.deleted_at IS NULL
                AND ((strftime('%s',o.paid_at) IS NOT NULL AND CAST(strftime('%s',o.paid_at) AS INTEGER) BETWEEN ? AND ?)
                  OR (strftime('%s',o.paid_at) IS NULL AND o.order_status IN ('paid','pending_ship','shipped','completed','refunding')
                    AND CAST(strftime('%s',o.created_at) AS INTEGER) BETWEEN ? AND ?))""",
                (p['cookie_id'],p['item_id'],p['started'],min(now,end-1),p['started'],min(now,end-1))).fetchall()
            gross = refunds = count = uncertain = 0
            for payment in payments:
                if not payment['paid_at']:
                    uncertain += 1
                    continue
                count += 1
                try:
                    gross += cents(payment['amount'])
                except ValueError:
                    uncertain += 1
                refunds += payment['refunded']
            cost = trial['cost_cents']
            net = gross-refunds-cost if cost is not None and not uncertain else None
            rows.append(dict(batch=p['id'],source=trial['source'],snapshot=json.loads(trial['snapshot'] or '{}'),
                             item=p['item_id'],title=p['title'],price=p['price'],
                             account=p['cookie_id'],started=p['started'],mature=now>=end,paid=count,
                             gross=gross,refunds=refunds,cost=cost,net=net,uncertain=uncertain))
    return sorted(rows,key=lambda r:-r['started'])
