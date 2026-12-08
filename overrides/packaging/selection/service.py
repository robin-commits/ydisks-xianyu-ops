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
import discovery
import heat_history
import trials
from market import (CATEGORIES, LEGACY_TOPICS, DEFAULT, ITEM, BatchTimeout, PlatformStop, STOP_REASONS, product, read_platform, resolve, strategy,
                    file_evidence, select_candidates, card_signature, recently_checked, rank, search_wants, within_price)

DATABASE='state/data/selection.sqlite'
PUBLISH_DATABASE='file:state/data/xianyu_data.db?mode=ro'
SOCKET='/run/ydisks-selection/service.sock'
WAKE=threading.Event()
SHANGHAI=ZoneInfo('Asia/Shanghai')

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
        conn.executescript(discovery.SCHEMA)
        conn.executescript(heat_history.SCHEMA)
        conn.execute(trials.SCHEMA)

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
            # 只扩展升级前明确全选的配置、排期和待执行搜索。已完成任务保留原始范围。
            for table, field, where in [('config','options','1'),('schedules','options','1'),
                                        ('jobs','args',"kind='search' AND state='queued'")]:
                rows = conn.execute(f'SELECT rowid,{field} FROM {table} WHERE {where}').fetchall()
                for row in rows:
                    options = json.loads(row[1])
                    if set(options.get('topics', [])) == set(LEGACY_TOPICS):
                        options['topics'] = list(CATEGORIES)
                        conn.execute(f'UPDATE {table} SET {field}=? WHERE rowid=?',(json.dumps(options),row[0]))
            conn.execute('PRAGMA user_version=2')

        if conn.execute('PRAGMA user_version').fetchone()[0] == 2:
            heat_history.migrate(conn,int(time.time()))
            conn.execute('PRAGMA user_version=3')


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


def state(conn,uid):
    pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
    jobs=conn.execute('SELECT id,kind,state,message,created FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 5',(uid,)).fetchall()
    snapshot = conn.execute('SELECT metadata,items FROM heat_boards WHERE uid=?',(uid,)).fetchone()
    manual_search = conn.execute(
        "SELECT id,kind,state,message,created,candidate_json,web_results,args,slot IS NOT NULL AS scheduled FROM jobs WHERE uid=? AND kind='search' ORDER BY id DESC LIMIT 1",
        (uid,)).fetchone()
    search_job = visible_job(manual_search)
    prior_page = None
    if search_job:
        keyword = json.loads(search_job.pop('args')).get('keyword','').strip()
        if keyword and not search_job['web_results']:
            prior_page = conn.execute("""SELECT id,kind,state,message,created,web_results FROM jobs WHERE uid=? AND kind='search'
              AND json_extract(web_results,'$.query')=? ORDER BY id DESC LIMIT 1""",(uid,keyword)).fetchone()
    check = conn.execute("""SELECT id,kind,state,message,created,check_result FROM jobs WHERE uid=? AND
        (kind='search' AND check_result IS NOT NULL AND trim(coalesce(json_extract(args,'$.keyword'),''))='') ORDER BY id DESC LIMIT 1""",(uid,)).fetchone()
    active_manual = conn.execute(
        "SELECT id,kind,state,message,created FROM jobs WHERE uid=? AND slot IS NULL AND state IN ('queued','running') LIMIT 1",
        (uid,)).fetchone()
    schedules = [dict(id=row['id'], options=strategy(json.loads(row['options'])), enabled=bool(row['enabled']))
                 for row in conn.execute('SELECT id,options,enabled FROM schedules WHERE uid=? ORDER BY rowid', (uid,))]
    options = json.loads(pref[0]) if pref else {}
    if 'topics' not in options:
        options['topics'] = list(CATEGORIES)
    options = strategy(options)
    return dict(options=options,schedules=schedules,manual_search=search_job,prior_page=visible_job(prior_page),
                latest_check=visible_job(check),pause=pause_info(conn,uid),
                active_manual=dict(active_manual) if active_manual else None,categories=list(CATEGORIES),topic_queries=CATEGORIES,jobs=[visible_job(j) for j in jobs],
                ranked=[dict(item,file_evidence=evidence) for item in (json.loads(snapshot['items']) if snapshot else [])
                        if (evidence := file_evidence(item))],
                snapshot=json.loads(snapshot['metadata']) if snapshot else None,
                imports=[json.loads(r['body']) for r in conn.execute('SELECT body FROM products WHERE uid=? AND imported=1 ORDER BY rowid DESC LIMIT 100',(uid,))],
                listings=listing_results(conn,uid),heat_history=heat_history.state(conn,uid,int(time.time()),options['minimum'],options['maximum']))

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
    if act in ('heat_watch','heat_enable','heat_review'):
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        if act=='heat_watch':
            heat_history.watch(conn,uid,data.get('item'),data.get('selected'))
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
    elif act=='search':
        enqueue(conn,uid,act,strategy(data['options']))
    elif act=='verify':
        raise ValueError('关键词搜索直接展示闲鱼结果，请刷新页面')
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
    stage='搜索首屏' if job['mode']=='search_batch' else '商品详情'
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


def unverified_cards(cards, details, opts):
    """只展示来自本轮搜索、价格合规且标题明确指向文件的未核验候选。"""
    checked = {d['item_id'] for d in details}
    summaries = []
    for card in cards:
        item = card['item_id']
        title = str(card.get('title') or '').strip()
        if item in checked or not ITEM.fullmatch(item) or not within_price(card, opts) or not file_evidence({'title':title}):
            continue
        # 保留搜索页展示的数量单位，绝不由「想要」推算收藏、浏览或成交。
        label = next((label.get('text','').strip() for label in card.get('labels',[])
                      if label.get('group')=='r3' and re.fullmatch(r'[0-9,.]+\s*(?:万|千)?\+?\s*人想要',label.get('text','').strip())), '')
        summaries.append(dict(item_id=item,title=title[:280],price=str(card['price']),want_label=label if search_wants(card)>=0 else ''))
    return summaries


def web_results(cards, query, opts):
    rows = []
    for position, card in enumerate(cards, 1):
        want_label = next((label['text'].strip() for label in card.get('labels', [])
                           if label.get('group') == 'r3' and label.get('text','').strip().endswith('人想要')), '')
        rows.append(dict(position=position, item_id=card['item_id'], title=str(card.get('title') or '')[:450],
                         price=str(card.get('price') or ''), want_label=want_label, within_price=within_price(card,opts)))
    return dict(query=query,minimum=opts['minimum'],maximum=opts['maximum'],cards=rows)


def keyword_search(uid,opts,job_id):
    query=opts['keyword'].strip()
    try:
        account,pages,stopped=read_batch(uid,mode='search_batch',queries=[query],options=opts,expected_account=None)
    except BatchTimeout:
        return '搜索首屏 · 读取超时','failed'
    if stopped:
        return stopped,'blocked'
    if len(pages)!=1 or not isinstance(pages[0],list):
        return '搜索首屏 · 未取得有效搜索页','failed'
    page=web_results(pages[0],query,opts)
    page.update(account=account,captured=int(time.time()))
    message=f'已读取闲鱼网页首屏 {len(page["cards"])} 件'
    with db() as conn:
        for card in pages[0]:
            heat_history.observe(conn,uid,card,page['captured'],'card')
        conn.execute("UPDATE jobs SET web_results=?,state='done',message=? WHERE uid=? AND id=?",
                     (json.dumps(page,ensure_ascii=False),message,uid,job_id))
    return message,'done'


def discover(uid, opts, job_id):
    with db() as conn:
        plan = discovery.make_plan(conn,uid,opts)
    queries = [entry['term'] for entry in plan]
    groups, missing = [], []
    account = stopped = None

    def progress(message):
        if job_id is not None:
            with db() as conn:
                conn.execute("UPDATE jobs SET message=? WHERE id=? AND uid=? AND state='running'", (message,job_id,uid))

    for start in range(0, len(queries), 4):
        batch = queries[start:start+4]
        progress(f"正在搜索第 {start+1}–{start+len(batch)} 个关键词，共 {len(queries)} 个")
        try:
            account, pages, stopped = read_batch(uid, mode='search_batch', queries=batch, options=opts, expected_account=account)
        except BatchTimeout:
            missing.extend(batch)
            continue
        if len(pages) > len(batch) or (not stopped and len(pages) != len(batch)):
            raise ValueError('搜索批次响应不完整')
        with db() as conn:
            for entry,cards in zip(plan[start:start+len(batch)],pages):
                if cards is None:
                    missing.append(entry['term'])
                else:
                    groups.append(cards)
                    captured=int(time.time())
                    for card in cards:
                        heat_history.observe(conn,uid,card,captured,'card')
                    if entry['source']!='custom':
                        entry.update(discovery.learn(conn,uid,opts,entry,cards))
        if stopped:
            missing.extend(queries[start+len(pages):])
            break
    if not groups and not stopped:
        raise ValueError('搜索首屏 · 未取得有效搜索页，未更新榜单')
    result = dict(query='、'.join(queries),plan=plan,missing=missing,stopped=stopped,
                  topics_read=len(queries)-len(missing),topics_total=len(queries))
    candidates=select_candidates(groups,opts['sort'])
    account,checked = check_candidates(uid,opts,job_id,account,candidates,stopped,progress)
    return account,dict(result,**checked)


def check_candidates(uid,opts,job_id,account,candidates,stopped,progress):
    details, pending = [], []
    with db() as conn:
        for card in candidates:
            row=conn.execute('SELECT body FROM detail_cache WHERE uid=? AND account=? AND item=? AND checked>?',
                             (uid,account,card['item_id'],int(time.time())-1800)).fetchone()
            cached=recently_checked(card,json.loads(row[0]),int(time.time())) if row else None
            if cached is None:
                pending.append(card)
            else:
                details.append(cached)
    reused=len(details)
    if job_id is not None:
        with db() as conn:
            conn.execute('UPDATE jobs SET candidate_json=? WHERE uid=? AND id=?',
                         (json.dumps(unverified_cards(candidates,details,opts),ensure_ascii=False),uid,job_id))
    for start in range(0,len(pending),5):
        if stopped:
            break
        batch = pending[start:start+5]
        signatures = {card['item_id']:card.get('card_signature') or card_signature(card) for card in batch}
        progress(f"商品详情 · 正在核验 {start+1}–{start+len(batch)}/{len(pending)}")
        try:
            account, rows, stopped = read_batch(uid, mode='detail_batch',ids=list(signatures),expected_account=account)
        except BatchTimeout:
            continue
        except ValueError as exc:
            stopped=str(exc)
            break
        with db() as conn:
            captured = int(time.time())
            for row in rows:
                row.update(card_signature=signatures.pop(row['item_id']), detail_checked_at=captured, detail_reused=False)
                cache_detail(conn,uid,account,row)
                heat_history.observe(conn,uid,row,captured,'detail')
                details.append(row)
    unavailable = len(candidates) - len(details)
    items = rank(details, opts)
    return account, dict(checked=len(candidates),reused=reused,details=details,items=items,
                         preview=unverified_cards(candidates,details,opts),unavailable=unavailable,stopped=stopped)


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
                cache_detail(conn,uid,account,dict(row,detail_checked_at=captured))
                if heat_history.observe(conn,uid,row,captured,'detail'):
                    recorded += 1
        if stopped:
            break
    message = f'已记录 {recorded}/{len(ids)} 件观察商品'
    if stopped:
        message += ' · '+stopped
    status = 'done' if recorded==len(ids) else ('partial' if recorded else 'blocked')
    return message,status


def run_job(job):
    uid=job['uid']
    opts=json.loads(job['args'])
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
            upsert(conn,uid,detail,True)
            heat_history.observe(conn,uid,detail,int(time.time()),'detail')
        return '已导入商品和卖家链接 · 检索账号 '+account, 'done'
    if job['kind']=='verify':
        return '关键词搜索已改为直接展示网页结果','done'
    opts=strategy(opts)
    if opts['keyword'].strip():
        return keyword_search(uid,opts,job['id'])
    account,result=discover(uid,opts,job['id'] if 'id' in job.keys() else None)
    query, items = result['query'], result['items']
    metadata = dict(source='cloud', account=account, query=query, sort=opts['sort'],
                    minimum=opts['minimum'], maximum=opts['maximum'], captured=int(time.time()),
                    missing_queries=result['missing'], unavailable=result['unavailable'], query_plan=result['plan'])
    checked = result['checked'] - result['unavailable']
    status = 'done'
    if result['stopped'] or result['unavailable'] or result['missing']:
        status = 'partial' if items else 'blocked'
    source = f"已读 {result['topics_read']}/{result['topics_total']} 个搜索词"
    message = f"{source}，已核验 {checked}/{result['checked']} 件候选，{len(items)} 件符合策略"
    if result['stopped']:
        message = result['stopped'] + '。' + message
    elif result['unavailable']:
        message += f"。商品详情 · {result['unavailable']} 件未取得有效详情，原因未确认"
    if result['reused']:
        message += f"（其中 {result['reused']} 件复用近期核验）"
    if status == 'blocked':
        message += '。本次未更新榜单。'
    if result.get('preview'):
        message += f" 本轮保留 {len(result['preview'])} 件搜索候选。"
    if status != 'blocked':
        metadata.update(partial=status == 'partial', verified=checked, candidates=result['checked'])
    with db() as conn:
        prior=conn.execute('SELECT metadata,items FROM heat_boards WHERE uid=?',(uid,)).fetchone()
        keep=status=='blocked' or (status=='partial' and prior and not json.loads(prior[0]).get('partial'))
        if not keep:
            save_board(conn, uid, metadata, items)
        else:
            for item in items:
                upsert(conn,uid,item,False)
            if prior and status!='blocked':
                message+='。原榜单已保留。'
        if 'id' in job.keys():
            eligible={item['item_id'] for item in items}
            prior_ids={r['item_id'] for r in json.loads(prior['items'])} if prior else set()
            entries={}
            for d in result['details']:
                key=d['item_id']
                label='不符合本次策略'
                if key in eligible:
                    label='新增入选' if key not in prior_ids else ('原榜已有' if d.get('detail_reused') else '已重新核验')
                entries[key]=dict(at=d['detail_checked_at'],reused=d.get('detail_reused',False),label=label)
            outcome=dict(query=query,captured=metadata['captured'],entries=entries,items=items,kept=bool(keep),account=account)
            conn.execute('UPDATE jobs SET check_result=? WHERE id=? AND uid=?',
                         (json.dumps(outcome,ensure_ascii=False),job['id'],uid))
        # 状态与快照在同一事务内提交，刷新或重启后两者保持一致。
        if 'id' in job.keys():
            conn.execute('UPDATE jobs SET state=?,message=?,candidate_json=? WHERE id=? AND uid=?',
                         (status,message,json.dumps(result.get('preview',[]),ensure_ascii=False),job['id'],uid))
    return message, status


def schedule(conn,now):
    minute = now.strftime('%H:%M')
    local_slot = now.strftime('%Y-%m-%d %H:%M')
    # 和任务编辑/暂停互斥，一个任务在北京时间的同一分钟只入队一次。
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    for uid,slot in heat_history.due(conn,now):
        enqueue(conn,uid,'review_heat',{},slot)
    for row in conn.execute('SELECT id,uid,options FROM schedules WHERE enabled=1'):
        opts = json.loads(row['options'])
        if now.weekday() not in opts['weekdays'] or minute != opts['at']:
            continue
        slot = local_slot if row['id']=='legacy' else row['id'] + ' ' + local_slot
        enqueue(conn, row['uid'], 'search', opts, slot)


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
            conn.execute("DELETE FROM jobs WHERE uid=? AND id NOT IN (SELECT id FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 100) AND created<?",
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
