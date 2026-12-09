"""本机套接字接收已认证的 Ydisks 用户操作，单个后台线程串行取数。"""
import datetime as dt
import json
import os
import re
import signal
import socketserver
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler
from zoneinfo import ZoneInfo
from contextlib import closing, contextmanager
import sitewide
import sample_board
import heat_history
import trials
from market import (DEFAULT, ITEM, BatchTimeout, PlatformStop, STOP_REASONS, product, read_platform, resolve, strategy,
                    cloud_delivery_evidence, rank)

DATABASE='state/data/selection.sqlite'
PUBLISH_DATABASE='file:state/data/xianyu_data.db?mode=ro'
SOCKET='/run/ydisks-selection/service.sock'
WAKE=threading.Event()
SHANGHAI=ZoneInfo('Asia/Shanghai')
RANKING_UNAVAILABLE=sitewide.NO_SOURCE

@contextmanager
def db():
    with closing(sqlite3.connect(DATABASE,timeout=6)) as conn:
        conn.row_factory=sqlite3.Row
        with conn: yield conn

def setup():
    with db() as conn:
        conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS config(uid INTEGER PRIMARY KEY, options TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS schedules(
          uid INTEGER NOT NULL, id TEXT NOT NULL, options TEXT NOT NULL, enabled INTEGER NOT NULL,
          PRIMARY KEY(uid,id));
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,kind TEXT NOT NULL,
          args TEXT NOT NULL,slot TEXT,state TEXT NOT NULL DEFAULT 'queued',message TEXT NOT NULL DEFAULT '',
          created INTEGER NOT NULL,UNIQUE(uid,slot));
        CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(uid,id);
        CREATE UNIQUE INDEX IF NOT EXISTS jobs_active ON jobs(uid) WHERE state IN ('queued','running') AND slot IS NULL;
        CREATE TABLE IF NOT EXISTS products(uid INTEGER,item TEXT,body TEXT NOT NULL,imported INTEGER DEFAULT 0,
          PRIMARY KEY(uid,item));
        CREATE TABLE IF NOT EXISTS heat_boards(uid INTEGER PRIMARY KEY, metadata TEXT NOT NULL, items TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS detail_cache(uid INTEGER,account TEXT,item TEXT,checked INTEGER,body TEXT NOT NULL,PRIMARY KEY(uid,account,item));
        CREATE TABLE IF NOT EXISTS selection_pause(uid INTEGER PRIMARY KEY,reason TEXT NOT NULL,until INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS listings(uid INTEGER,item TEXT,target TEXT,batch TEXT,PRIMARY KEY(uid,item,target));
        UPDATE jobs SET state='failed',message='服务重启中断了本次读取，可以重新执行' WHERE state='running';
        """)

        columns = {column[1] for column in conn.execute('PRAGMA table_info(jobs)')}
        if 'candidate_json' not in columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN candidate_json TEXT")
        if 'web_results' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN web_results TEXT')
        if 'check_result' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN check_result TEXT')
            for uid,metadata,items in conn.execute('SELECT uid,metadata,items FROM heat_boards'):
                account = json.loads(metadata).get('account')
                for item in json.loads(items):
                    if account and item.get('detail_checked_at'):
                        cache_detail(conn,uid,account,item)
        conn.executescript(heat_history.SCHEMA)
        conn.execute(trials.SCHEMA)
        conn.executescript(sample_board.SCHEMA)

        # 升级时只转换一次旧排期，保留原来的星期、价格及触发记录。
        if conn.execute('PRAGMA user_version').fetchone()[0] == 0:
            for row in conn.execute('SELECT uid,options FROM config').fetchall():
                options = json.loads(row['options'])
                if options.get('weekdays'):
                    save_legacy_schedule(conn, row['uid'], options)
                if not options.get('minimum') and not options.get('maximum'):
                    options.update(minimum=DEFAULT['minimum'], maximum=DEFAULT['maximum'])
                    conn.execute('UPDATE config SET options=? WHERE uid=?', (json.dumps(options), row['uid']))
            conn.execute('PRAGMA user_version=1')

        if conn.execute('PRAGMA user_version').fetchone()[0] == 1:
            conn.execute('PRAGMA user_version=2')

        if conn.execute('PRAGMA user_version').fetchone()[0] == 2:
            heat_history.migrate(conn,int(time.time()))
            conn.execute('PRAGMA user_version=3')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 3:
            # 配置和排期保留用户、时间和自定义价格。排期不再产生旧采集任务。
            for table in ('config', 'schedules'):
                for rowid, encoded in conn.execute(f'SELECT rowid,options FROM {table}').fetchall():
                    old = json.loads(encoded)
                    if table == 'config' and str(old.get('minimum')) == '0' and str(old.get('maximum')) == '5':
                        old['minimum'] = DEFAULT['minimum']
                    conn.execute(f'UPDATE {table} SET options=? WHERE rowid=?',(json.dumps(strategy(old)),rowid))
            conn.execute("UPDATE jobs SET state='blocked', message=?, args='{}' WHERE kind IN ('search','verify') AND state='queued'",
                         (RANKING_UNAVAILABLE,))
            conn.execute('DROP TABLE IF EXISTS discovery_terms')
            conn.execute('PRAGMA user_version=4')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 4:
            sample_board.seed_history(conn)
            conn.execute('PRAGMA user_version=5')


def save_legacy_schedule(conn, uid, options):
    if options['weekdays']:
        conn.execute("""INSERT INTO schedules VALUES(?, 'legacy', ?, 1)
                     ON CONFLICT(uid,id) DO UPDATE SET options=excluded.options,enabled=1""",
                     (uid, json.dumps(options)))
    else:
        conn.execute("DELETE FROM schedules WHERE uid=? AND id='legacy'", (uid,))


def change_schedule(conn, uid, data):
    action_name = data['action']
    task_id = data.get('id', '')
    if not isinstance(task_id, str) or not (task_id == 'legacy' or re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', task_id)):
        raise ValueError('定时任务 ID 无效')
    if action_name in ('create_schedule', 'edit_schedule'):
        options = strategy(data['options'])
        if not options['weekdays']:
            raise ValueError('请至少选择一天')
        options['weekdays'] = sorted(set(options['weekdays']))
        if data.get('scope')=='sample':
            options['scope']='sample'
        encoded = json.dumps(options)
        if action_name == 'create_schedule':
            if task_id == 'legacy':
                raise ValueError('任务 ID 已保留')
            conn.execute('INSERT INTO schedules VALUES(?,?,?,1) ON CONFLICT(uid,id) DO NOTHING',
                         (uid, task_id, encoded))
            existing = conn.execute('SELECT options FROM schedules WHERE uid=? AND id=?', (uid, task_id)).fetchone()
            if existing['options'] != encoded:
                raise ValueError('同一任务已经保存，请重新打开编辑')
            return
        changed = conn.execute('UPDATE schedules SET options=? WHERE uid=? AND id=?', (encoded, uid, task_id))
    elif action_name == 'toggle_schedule':
        if type(data.get('enabled')) is not bool:
            raise ValueError('任务启用状态无效')
        changed = conn.execute('UPDATE schedules SET enabled=? WHERE uid=? AND id=?', (data['enabled'], uid, task_id))
    else:
        conn.execute('DELETE FROM schedules WHERE uid=? AND id=?', (uid, task_id))
        return
    if changed.rowcount == 0:
        raise ValueError('定时任务已不存在')

def visible_job(row):
    if row is None:
        return None
    job = dict(row)
    if 'candidate_json' in job:
        job['unverified'] = json.loads(job.pop('candidate_json') or '[]')
    if 'web_results' in job:
        job['web_results'] = json.loads(job['web_results'] or 'null')
    if 'check_result' in job:
        job['check_result'] = json.loads(job['check_result'] or 'null')
    # 旧版的失败记录没有核验计数，只能确认它没有生成新榜。
    if job['state'] == 'failed' and job['kind'] == 'search' and job['message'] == '闲鱼已限制此云端浏览器的访问，未取得商品数据':
        job.update(state='blocked', message='闲鱼限制了云端访问，本次未生成新榜。')
    return job


def listing_results(conn, uid):
    listings = [dict(row) for row in conn.execute(
        'SELECT item,target,batch FROM listings WHERE uid=?', (uid,))]
    if not listings:
        return listings
    # 一次只读查询汇总已绑定批次，限定用户、目标账号和单商品批次。
    with closing(sqlite3.connect(PUBLISH_DATABASE, uri=True, timeout=2)) as published:
        published.row_factory = sqlite3.Row
        details = {row['batch']: dict(row) for row in published.execute("""
            SELECT b.id AS batch,b.status,r.cookie_id,r.status AS row_status,
                   r.item_id AS target_item,r.error_message,r.failure_kind
            FROM item_publish_batches b JOIN item_publish_batch_rows r ON r.batch_id=b.id
            WHERE b.user_id=? AND b.total_count=1 AND b.id IN (SELECT value FROM json_each(?))
        """, (uid, json.dumps([entry['batch'] for entry in listings])))}
    for entry in listings:
        result = details.get(entry['batch'])
        if result and result['cookie_id'] == entry['target']:
            entry.update(result)
    return listings


def state(conn,uid,page=1):
    pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
    jobs=conn.execute('SELECT id,kind,state,message,created FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 5',(uid,)).fetchall()
    snapshot = conn.execute('SELECT metadata,items FROM heat_boards WHERE uid=?',(uid,)).fetchone()
    active_manual = conn.execute(
        "SELECT id,kind,state,message,created FROM jobs WHERE uid=? AND slot IS NULL AND state IN ('queued','running') LIMIT 1",
        (uid,)).fetchone()
    schedules = [dict(id=row['id'], options=strategy(json.loads(row['options'])), enabled=bool(row['enabled']))
                 for row in conn.execute('SELECT id,options,enabled FROM schedules WHERE uid=? ORDER BY rowid', (uid,))]
    options = json.loads(pref[0]) if pref else {}
    options = strategy(options)
    metadata = json.loads(snapshot['metadata']) if snapshot else None
    if metadata:
        metadata = {k: metadata[k] for k in ('source','captured','sort','account','partial') if k in metadata}
    sample_opts=sample_board.options(conn,uid,options)
    history_total=conn.execute("SELECT count(*) FROM jobs WHERE uid=? AND kind='sample'",(uid,)).fetchone()[0]
    result=dict(history_total=history_total,options=options,schedules=schedules,ranking_source=sitewide.view(options),sample_board=sample_board.board(conn,uid,sample_opts,page),
                sample_hold=next((r[0] for r in conn.execute('SELECT reason FROM sample_holds WHERE uid=?',(uid,))),None),
                sample_job=visible_job(conn.execute("SELECT id,kind,state,created,message FROM jobs WHERE uid=? AND kind='sample' ORDER BY id DESC LIMIT 1",(uid,)).fetchone()),
                pause=pause_info(conn,uid),active_manual=dict(active_manual) if active_manual else None,
                jobs=[visible_job(j) for j in jobs if j['kind'] not in ('search','verify')],
                ranked=[dict(item,file_evidence=evidence) for item in rank(json.loads(snapshot['items']) if snapshot else [], options)
                        if (evidence := cloud_delivery_evidence(item))],
                snapshot=metadata,
                imports=[json.loads(r['body']) for r in conn.execute('SELECT body FROM products WHERE uid=? AND imported=1 ORDER BY rowid DESC LIMIT 100',(uid,))],
                listings=listing_results(conn,uid),heat_history=heat_history.state(conn,uid,int(time.time()),sample_opts['minimum'],sample_opts['maximum'],sample_opts['sort']))
    # 只为本次响应中可见的商品查询候选标记，候选名单独立分页。
    heat=result['heat_history']
    ids={p['item_id'] for rows in (result['sample_board']['items'],result['ranking_source'].get('items',[]),
                                    result['imports'],result['ranked']) for p in rows}
    ids.update(r['item'] for rows in heat['rising_windows'].values() for r in rows)
    heat['saved_visible']=[row[0] for row in conn.execute("""SELECT item FROM heat_candidates
        WHERE uid=? AND item IN (SELECT value FROM json_each(?))""",(uid,json.dumps(sorted(ids))))]
    return result


def enqueue(conn,uid,kind,args,slot=None):
    try:
        conn.execute('INSERT INTO jobs(uid,kind,args,slot,created) VALUES(?,?,?,?,?)',
                     (uid,kind,json.dumps(args),slot,int(time.time())))
    except sqlite3.IntegrityError:
        if slot:return
        raise ValueError('当前已有任务，请等待其完成') from None
    WAKE.set()

def action(conn,uid,data):
    act=data.get('action')
    if act=='candidate_page':
        return heat_history.candidate_page(conn,uid,data.get('page',1))
    if act=='sample_history':
        return sample_board.history(conn,uid,data.get('page',1))
    if act=='sample_page':
        # 翻页只读取本机已保存的样本，返回同一用户的策略和任务状态。
        return state(conn,uid,data.get('page',1))
    if act=='sitewide_product':
        # 只登记当前用户可见、符合其保存策略的真实榜单商品，供现有发布和观察流程使用。
        pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
        board=sitewide.view(json.loads(pref[0]) if pref else {})
        item=next((p for p in board['items'] if p['item_id']==data.get('item')),None)
        if item is None:
            raise ValueError('当前榜单已更新，请刷新重新选择')
        upsert(conn,uid,item,False)
        heat_history.observe(conn,uid,item,board['as_of'],'detail')
        return {'product':item}
    if act=='sample':
        opts=strategy(data.get('options',{}))
        if pause_info(conn,uid):
            raise ValueError('闲鱼当前限制读取，请查看页面提示')
        enqueue(conn,uid,'sample',opts)
        conn.execute('INSERT OR REPLACE INTO sample_preferences VALUES(?,?)',(uid,json.dumps(opts)))
        return {'ok':True}
    if act=='trial_report':
        return {'rows':trials.report(conn,uid,PUBLISH_DATABASE,int(time.time()))}
    if act=='trial_cost':
        trials.save_cost(conn,uid,data.get('batch'),data.get('cost'))
        return {'ok':True}
    if act=='material_product':
        product_row = conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,data.get('item'))).fetchone()
        if not product_row:
            raise ValueError('请先从分享导入核验该商品')
        return {'product':json.loads(product_row[0])}
    if act in ('heat_watch','heat_enable','heat_review','heat_prioritize'):
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        if act=='heat_watch':
            heat_history.watch(conn,uid,data.get('item'),data.get('selected'))
        elif act=='heat_prioritize':
            heat_history.prioritize(conn,uid,data.get('item'),data.get('replace'))
        elif act=='heat_enable':
            heat_history.set_enabled(conn,uid,data.get('enabled'),int(time.time()))
        elif heat_history.watched(conn,uid):
            enqueue(conn,uid,'review_heat',{})
        else:
            raise ValueError('请先添加观察商品')
    elif act in ('create_schedule','edit_schedule','toggle_schedule','delete_schedule'):
        change_schedule(conn, uid, data)
    elif act in ('save','save_defaults'):
        options=strategy(data['options'])
        if act == 'save':
            save_legacy_schedule(conn, uid, options)
        else:
            options['weekdays'] = []
        conn.execute('INSERT OR REPLACE INTO config VALUES(?,?)',(uid,json.dumps(options)))
        conn.execute('DELETE FROM sample_preferences WHERE uid=?',(uid,))
    elif act in ('search','verify'):
        raise ValueError(RANKING_UNAVAILABLE)
    elif act=='import':
        text=data.get('text','')
        if not isinstance(text,str) or not 1<=len(text)<=2500:raise ValueError('请粘贴商品分享文本')
        enqueue(conn,uid,act,{'text':text})
    elif act=='delete_import':
        item=data.get('item')
        if not isinstance(item,str) or not ITEM.fullmatch(item):
            raise ValueError('请选择有效的分享导入记录')
        # 来源商品可同时上榜，发布关联也按此 ID 恢复；只移除本用户的导入标记。
        conn.execute('UPDATE products SET imported=0 WHERE uid=? AND item=? AND imported=1',(uid,item))
    elif act=='bind':
        item,target,batch=(str(data.get(k,'')) for k in ('item','target','batch'))
        if not ITEM.fullmatch(item) or not target.isdigit() or not re.fullmatch(r'batch_[A-Za-z0-9_-]{1,120}',batch):
            raise ValueError('发布批次参数无效')
        if not conn.execute('SELECT 1 FROM products WHERE uid=? AND item=?',(uid,item)).fetchone():raise ValueError('找不到来源商品')
        inserted=conn.execute('INSERT OR IGNORE INTO listings VALUES(?,?,?,?)',(uid,item,target,batch)).rowcount
        source=data.get('source')
        if inserted and source in ('rising','wanted'):
            if source=='wanted':
                snap=conn.execute('SELECT metadata,items FROM heat_boards WHERE uid=?',(uid,)).fetchone()
                valid=snap and json.loads(snap['metadata']).get('sort')=='want_count' and any(
                    r.get('item_id')==item for r in json.loads(snap['items']))
            else:
                pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
                opts=strategy(json.loads(pref[0]) if pref else {})
                opts=sample_board.options(conn,uid,opts)
                groups=heat_history.state(conn,uid,int(time.time()),opts['minimum'],opts['maximum'])['directions']['ranked']
                valid=any(r['item']==item and r['delta']>0 for g in groups for r in g['items'])
            if not valid:
                raise ValueError('选品榜已更新，请刷新后重新选择')
            conn.execute('INSERT INTO selection_trials(uid,item,target,batch,source) VALUES(?,?,?,?,?)',
                         (uid,item,target,batch,source))
        saved=conn.execute('SELECT batch FROM listings WHERE uid=? AND item=? AND target=?',(uid,item,target)).fetchone()[0]
        return {'batch':saved}
    else:raise ValueError('未知选品操作')
    return {'ok':True}

def upsert(conn,uid,item,imported):
    conn.execute("""INSERT INTO products VALUES(?,?,?,?) ON CONFLICT(uid,item) DO UPDATE SET
        body=excluded.body,imported=max(products.imported,excluded.imported)""",
        (uid,item['item_id'],json.dumps(item,ensure_ascii=False),int(imported)))

def save_board(conn, uid, metadata, items):
    for detail in items:
        upsert(conn, uid, detail, False)
    conn.execute('INSERT OR REPLACE INTO heat_boards VALUES(?,?,?)',
                 (uid, json.dumps(metadata, ensure_ascii=False), json.dumps(items, ensure_ascii=False)))


def cache_detail(conn,uid,account,item):
    conn.execute('INSERT OR REPLACE INTO detail_cache VALUES(?,?,?,?,?)',
                 (uid,account,item['item_id'],item['detail_checked_at'],json.dumps(item,ensure_ascii=False)))

def pause_info(conn,uid):
    row=conn.execute('SELECT reason,until FROM selection_pause WHERE uid=? AND until>?',(uid,int(time.time()))).fetchone()
    return dict(row) if row else None

def stop_message(uid,code,stage):
    reason=STOP_REASONS[code]
    if code in ('RATE_LIMITED','VERIFY_REQUIRED','PLATFORM_ACCESS_DENIED'):
        until=int(time.time())+1800
        with db() as conn:
            conn.execute('INSERT OR REPLACE INTO selection_pause VALUES(?,?,?)',(uid,reason,until))
        reason+='；选品请求暂停至 '+dt.datetime.fromtimestamp(until,SHANGHAI).strftime('%H:%M')
    return stage+' · '+reason

def paused_message(uid,stage):
    with db() as conn:
        pause=pause_info(conn,uid)
    if pause:
        until=dt.datetime.fromtimestamp(pause['until'],SHANGHAI).strftime('%H:%M')
        return f"{stage} · {pause['reason']}，选品请求已暂停至 {until}"


def read_batch(uid, **job):
    stage='首页推荐' if job['mode']=='recommendations' else '商品详情'
    paused=paused_message(uid,stage)
    if paused:
        return job.get('expected_account'),[],paused
    try:
        account, payload = read_platform(uid, **job)
    except PlatformStop as exc:
        return job.get('expected_account'),[],stop_message(uid,exc.code,stage)
    except BatchTimeout:
        raise
    except ValueError as exc:
        raise ValueError(stage+' · '+str(exc)) from exc
    if job['expected_account'] is not None and account != job['expected_account']:
        raise ValueError('检索账号排序已变更，请重新选品')
    # 兼容旧读取器返回的完整列表。
    if isinstance(payload, list):
        return account, payload, None
    rows, code = payload['rows'], payload['stopped']
    if not isinstance(rows, list) or (code is not None and code not in STOP_REASONS):
        raise ValueError('读取批次响应无效')
    return account, rows, stop_message(uid,code,stage) if code else None


def review_heat(uid, scheduled):
    with db() as conn:
        if scheduled and not conn.execute('SELECT 1 FROM heat_tracking WHERE uid=? AND enabled=1',(uid,)).fetchone():
            return '定时复查已暂停', 'done'
        ids = heat_history.watched(conn,uid)
    account = stopped = None
    recorded = 0
    for start in range(0,len(ids),5):
        batch = ids[start:start+5]
        try:
            account, rows, stopped = read_batch(uid,mode='detail_batch',ids=batch,expected_account=account)
        except BatchTimeout:
            stopped = '本次复查超时'
            break
        with db() as conn:
            captured = int(time.time())
            for row in rows:
                if row['item_id'] not in batch:
                    raise ValueError('复查商品 ID 不匹配')
                row['detail_checked_at']=captured
                cache_detail(conn,uid,account,row)
                upsert(conn,uid,row,False)
                if heat_history.observe(conn,uid,row,captured,'detail'):
                    recorded += 1
        if stopped:
            break
    message = f'已记录 {recorded}/{len(ids)} 件观察商品'
    if stopped:
        message += ' · '+stopped
    status = 'done' if recorded==len(ids) else ('partial' if recorded else 'blocked')
    return message,status


def collect_sample(uid,opts,job_id=None):
    # 每轮一页推荐、至多三个缺少详情的 ID，串行读取；平台中断后不追加读取。
    account,cards,stop=read_batch(uid,mode='recommendations',expected_account=None)
    if stop:
        with db() as conn:
            conn.execute('INSERT OR REPLACE INTO sample_holds VALUES(?,?)',(uid,stop))
        return stop,'blocked'
    now=int(time.time())
    with db() as conn:
        if job_id is not None:
            sample_board.record_home(conn,uid,job_id,cards)
        sample_board.remember(conn,uid,cards,now)
        ids=sample_board.next_details(conn,uid,opts,now)
    details=[]
    if ids:
        time.sleep(5)
        account,details,stop=read_batch(uid,mode='detail_batch',expected_account=account,ids=ids,spaced=True)
        captured=int(time.time())
        with db() as conn:
            for item in details:
                if item['item_id'] not in ids:
                    raise ValueError('推荐商品 ID 不匹配')
                item['detail_checked_at']=captured
                upsert(conn,uid,item,False)
                cache_detail(conn,uid,account,item)
                heat_history.observe(conn,uid,item,captured,'detail')
            if job_id is not None:
                sample_board.record_details(conn,job_id,details)
            attempted=[item['item_id'] for item in details] if stop else ids
            conn.executemany('UPDATE recommendation_cards SET attempted=? WHERE uid=? AND item=?',
                             ((captured,uid,item) for item in attempted))
    with db() as conn:
        if job_id is not None and not ids:
            sample_board.record_details(conn,job_id,[])
        if stop:
            conn.execute('INSERT OR REPLACE INTO sample_holds VALUES(?,?)',(uid,stop))
        else:
            conn.execute('DELETE FROM sample_holds WHERE uid=?',(uid,))
        summary=sample_board.board(conn,uid,opts)
    message=f"本轮首页 {len(cards)} 件，读取详情 {len(details)} 件。当前价格范围内可排名 {summary['eligible']-summary['missing']} 件"
    if stop:
        return message+' · '+stop,'partial' if cards or details else 'blocked'
    if ids and len(details)!=len(ids):
        return message+' · 部分详情未返回','partial'
    return message,'done'


def run_job(job):
    uid=job['uid']
    opts=json.loads(job['args'])
    if job['kind']=='sample':
        return collect_sample(uid,strategy(opts),job['id'])
    if job['kind']=='sitewide':
        board=sitewide.view(opts)
        if not board['available'] or board['missing']:
            return board['reason'],'blocked'
        with db() as conn:
            for item in board['items']:
                upsert(conn,uid,item,False)
                heat_history.observe(conn,uid,item,board['as_of'],'detail')
        return f"价格范围内 {board['eligible']} 件，已记录前 {len(board['items'])} 件",'done'
    if job['kind']=='review_heat':
        return review_heat(uid,bool(job['slot']))
    if job['kind']=='import':
        paused=paused_message(uid,'分享详情')
        if paused:return paused,'blocked'
        item=resolve(opts['text'])
        try:
            account,raw=read_platform(uid,mode='item',item=item)
        except PlatformStop as exc:
            return stop_message(uid,exc.code,'分享详情'),'blocked'
        detail=product(raw,item)
        with db() as conn:
            cache_detail(conn,uid,account,dict(detail,detail_checked_at=int(time.time())))
            detail['detail_checked_at']=int(time.time())
            upsert(conn,uid,detail,True)
            heat_history.observe(conn,uid,detail,int(time.time()),'detail')
        return '已导入商品和卖家链接 · 检索账号 '+account, 'done'
    return RANKING_UNAVAILABLE, 'blocked'


def schedule(conn,now):
    # 和任务编辑/暂停互斥，一个任务在北京时间的同一分钟只入队一次。
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    for uid,slot in heat_history.due(conn,now):
        enqueue(conn,uid,'review_heat',{},slot)
    default_kind='sitewide' if sitewide.CATALOG.is_file() else 'sample'
    for uid, task, raw in conn.execute('SELECT uid,id,options FROM schedules WHERE enabled=1'):
        stored=json.loads(raw)
        kind='sample' if stored.get('scope')=='sample' else default_kind
        opts=strategy(stored)
        if now.weekday() in opts['weekdays'] and now.strftime('%H:%M')==opts['at']:
            if kind=='sample' and (pause_info(conn,uid) or conn.execute('SELECT 1 FROM sample_holds WHERE uid=?',(uid,)).fetchone()):
                continue
            slot=kind+' '+task+' '+now.strftime('%Y-%m-%d %H:%M')
            enqueue(conn,uid,kind,opts,slot)


def scheduler():
    while True:
        with db() as conn:schedule(conn,dt.datetime.now(SHANGHAI))
        time.sleep(10)

def worker():
    while True:
        with db() as conn:
            job=conn.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if job:conn.execute("UPDATE jobs SET state='running' WHERE id=?",(job['id'],))
        if not job:
            WAKE.wait(3)
            WAKE.clear()
            continue
        try:
            message,status=run_job(job)
        except (ValueError,KeyError,TypeError) as exc:
            message=str(exc) if type(exc) is ValueError else '平台字段不完整，无法核实商品'
            status='failed'
        except Exception:
            message,status='平台读取超时或服务不可用，请稍后重试','failed'
        with db() as conn:
            conn.execute('UPDATE jobs SET state=?,message=? WHERE id=?',(status,message[:300],job['id']))
            conn.execute('DELETE FROM detail_cache WHERE checked<?',(int(time.time())-1800,))
            conn.execute("DELETE FROM heat_samples WHERE uid=? AND at<?",(job['uid'],int(time.time())-30*heat_history.DAY))
            conn.execute("DELETE FROM jobs WHERE uid=? AND kind!='sample' AND id NOT IN (SELECT id FROM jobs WHERE uid=? AND kind!='sample' ORDER BY id DESC LIMIT 100) AND created<?",
                         (job['uid'],job['uid'],int(time.time())-86400))

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def answer(self,code,data):
        payload=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
    def serve(self):
        try:
            uid=int(self.headers['X-Selection-Owner'])
            if uid<1 or self.path!='/selection':raise ValueError('无效身份')
            with db() as conn:
                if self.command=='GET': result=state(conn,uid)
                else:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=16384:raise ValueError('请求大小无效')
                    data=json.loads(self.rfile.read(length))
                    if not isinstance(data,dict):raise ValueError('请求无效')
                    result=action(conn,uid,data)
        except (TypeError,KeyError,ValueError) as exc:self.answer(400,{'message':str(exc)})
        except sqlite3.Error:self.answer(503,{'message':'选品数据库暂不可用'})
        else:self.answer(200,result)
    do_GET=serve
    do_POST=serve

if __name__=='__main__':
    setup()
    if os.path.exists(SOCKET):os.unlink(SOCKET)
    with socketserver.UnixStreamServer(SOCKET,Handler) as server:
        os.chmod(SOCKET,0o600)
        threading.Thread(target=worker,daemon=True).start()
        threading.Thread(target=scheduler,daemon=True).start()
        server.serve_forever()
