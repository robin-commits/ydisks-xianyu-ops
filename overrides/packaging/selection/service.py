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
import resource_match
import heat_history
import trials
import today
import explore
import opportunity
from market import (DEFAULT, ITEM, HEAT_METRICS, BatchTimeout, PlatformStop, STOP_REASONS, product, read_platform, resolve, strategy,
                    cloud_delivery_evidence, rank)

DATABASE='state/data/selection.sqlite'
PUBLISH_DATABASE='file:state/data/xianyu_data.db?mode=ro'
SOCKET='/run/ydisks-selection/service.sock'
WAKE=threading.Event()
SHANGHAI=ZoneInfo('Asia/Shanghai')
RANKING_UNAVAILABLE=sitewide.NO_SOURCE
REVIEW_BATCH_SIZE=5
REVIEW_INTERVAL=6*3600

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
        CREATE TABLE IF NOT EXISTS products(uid INTEGER,item TEXT,body TEXT NOT NULL,imported INTEGER DEFAULT 0,collected_at INTEGER,
          PRIMARY KEY(uid,item));
        CREATE TABLE IF NOT EXISTS heat_boards(uid INTEGER PRIMARY KEY, metadata TEXT NOT NULL, items TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS detail_cache(uid INTEGER,account TEXT,item TEXT,checked INTEGER,body TEXT NOT NULL,PRIMARY KEY(uid,account,item));
        CREATE TABLE IF NOT EXISTS selection_pause(uid INTEGER PRIMARY KEY,reason TEXT NOT NULL,until INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS selection_accounts(uid INTEGER PRIMARY KEY,
          rotation INTEGER NOT NULL DEFAULT 1,anchor TEXT NOT NULL DEFAULT '',last_account TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS listings(uid INTEGER,item TEXT,target TEXT,batch TEXT,PRIMARY KEY(uid,item,target));
        UPDATE jobs SET state='failed',message='服务重启中断了本次读取，可以重新执行' WHERE state='running';
        """)

        account_columns = {column[1] for column in conn.execute('PRAGMA table_info(selection_accounts)')}
        for column in ('review_anchor', 'last_review_account'):
            if column not in account_columns:
                conn.execute(f"ALTER TABLE selection_accounts ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")

        if 'sample_seen' not in account_columns:
            # NULL 表示旧版首次升级，空数组表示用户主动切换了采集方式。
            conn.execute('ALTER TABLE selection_accounts ADD COLUMN sample_seen TEXT')
        # 手动采集与复查共用一个名额，分享导入可独立排队但不能重复提交。
        conn.execute('DROP INDEX IF EXISTS jobs_active')
        conn.execute("CREATE UNIQUE INDEX jobs_active ON jobs(uid) WHERE state IN ('queued','running') AND slot IS NULL AND kind!='import'")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS jobs_import_active ON jobs(uid) WHERE state IN ('queued','running') AND kind='import'")

        columns = {column[1] for column in conn.execute('PRAGMA table_info(jobs)')}
        if 'sample_account' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN sample_account TEXT')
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
        conn.executescript(explore.SCHEMA)
        conn.executescript(opportunity.SCHEMA)
        trials.setup(conn)
        # 已安装实例仅在旧视图缺少移除条件时重建视图，不改原始采集记录。
        view=conn.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='sample_visible_history'").fetchone()
        upgrade='DROP VIEW sample_visible_history;' if view and 'selection_removed' not in view[0] else ''
        conn.executescript('BEGIN IMMEDIATE;'+upgrade+sample_board.SCHEMA+'COMMIT;')
        if 'collected_at' not in {column[1] for column in conn.execute('PRAGMA table_info(products)')}:
            conn.execute('ALTER TABLE products ADD COLUMN collected_at INTEGER')
        if 'current' not in {column[1] for column in conn.execute('PRAGMA table_info(collection_history)')}:
            # 既有条目已属于历史，升级不推测或伪造本轮的新增商品。
            conn.execute('ALTER TABLE collection_history ADD COLUMN current INTEGER NOT NULL DEFAULT 0')
        if 'first_seen' not in {column[1] for column in conn.execute('PRAGMA table_info(collection_history)')}:
            conn.execute('ALTER TABLE collection_history ADD COLUMN first_seen INTEGER NOT NULL DEFAULT 0')
            conn.execute('''UPDATE collection_history AS h SET first_seen=min(at,coalesce(
                (SELECT min(s.at) FROM heat_samples s WHERE s.uid=h.uid AND s.item=h.item),at))''')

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
            conn.execute('PRAGMA user_version=5')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 5:
            sample_board.migrate(conn,protected_history)
            conn.execute('PRAGMA user_version=6')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 6:
            conn.execute('PRAGMA user_version=7')
        if conn.execute('PRAGMA user_version').fetchone()[0] in (7,8):
            # 既有导入只回填一次，之后尊重手动移出与末位淘汰记录。
            for uid,key in conn.execute('SELECT uid,item FROM products WHERE imported=1 ORDER BY rowid').fetchall():
                heat_history.watch(conn,uid,key,True,automatic=True)
            conn.execute('PRAGMA user_version=9')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 9:
            sample_board.restore_history(conn)
            conn.execute('PRAGMA user_version=10')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 10:
            conn.execute('PRAGMA user_version=11')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 11:
            # 旧版未单独记录入库时间，只恢复同用户同商品最早可追溯时间；无法追溯时保留空值。
            conn.execute("""UPDATE products SET collected_at=(SELECT min(at) FROM (
                SELECT first_seen AS at FROM collection_history h WHERE h.uid=products.uid AND h.item=products.item
                UNION ALL SELECT at FROM collection_history h WHERE h.uid=products.uid AND h.item=products.item
                UNION ALL SELECT min(at) FROM heat_samples s WHERE s.uid=products.uid AND s.item=products.item
                UNION ALL SELECT json_extract(products.body,'$.detail_checked_at')
                    WHERE json_type(products.body,'$.detail_checked_at')='integer'
                UNION ALL SELECT json_extract(products.body,'$.collected_at')
                    WHERE json_type(products.body,'$.collected_at')='integer'
                ) WHERE typeof(at)='integer' AND at>0) WHERE collected_at IS NULL""")
            conn.execute('PRAGMA user_version=12')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 12:
            heat_history.recover_saved_samples(conn,int(time.time()))
            conn.execute('PRAGMA user_version=13')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 13:
            heat_history.migrate_reviews(conn)
            conn.execute('PRAGMA user_version=14')
        if conn.execute('PRAGMA user_version').fetchone()[0] == 14:
            for (uid,) in conn.execute('SELECT DISTINCT uid FROM collection_history WHERE current=1').fetchall():
                sample_board.reconcile_current(conn,uid,current_options(conn,uid),protected_history)
            conn.execute('PRAGMA user_version=15')
        for (uid,) in conn.execute('SELECT DISTINCT uid FROM collection_history').fetchall():
            sample_board.prune_history(conn,uid,int(time.time()),protected_history)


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


def visible_listings(conn, uid):
    """仅给选品页面补充同款的发布状态，不写发布关联、试卖归因或历史保护。"""
    listings = listing_results(conn, uid)
    published = [r for r in listings if r.get('row_status') == 'success' and r.get('target_item')]
    if not published:
        return listings
    direct = {(r['item'], r['target']) for r in listings}
    keys = {}
    for item, title, description in conn.execute("""
            SELECT p.item,json_extract(p.body,'$.title'),json_extract(p.body,'$.description')
            FROM products p WHERE p.uid=? AND (p.imported=1
              OR EXISTS (SELECT 1 FROM sample_visible_history h WHERE h.uid=p.uid AND h.item=p.item)
              OR EXISTS (SELECT 1 FROM listings l WHERE l.uid=p.uid AND l.item=p.item))""", (uid,)):
        key = resource_match.publication_key(title, description)
        if key:
            keys[item] = key
    matches = {}
    for row in published:
        key = keys.get(row['item'])
        if key:
            matches.setdefault(key, {}).setdefault(row['target'], []).append(row)
    for item, key in keys.items():
        for target, sources in matches.get(key, {}).items():
            # 明确关联（包括失败和处理中）优先。有多个不同目标商品时不猜测链接。
            if (item, target) not in direct and len({r['target_item'] for r in sources}) == 1:
                listings.append(dict(sources[0], item=item))
    return listings


def protected_history(conn, uid):
    """任一同用户、同目标账号的单商品批次成功即保护来源，明确失败的记录仍按原规则处理。"""
    try:
        linked = listing_results(conn, uid)
    except sqlite3.Error:
        # 发布库临时不可用时只暂缓清理有关联的来源，下次清理再次核对。
        return {row[0] for row in conn.execute('SELECT item FROM listings WHERE uid=?', (uid,))}
    return {row['item'] for row in linked if row.get('row_status') == 'success' and row.get('target_item')}


def state(conn,uid,page=1):
    release_expired_pause(conn,uid)
    pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
    jobs=conn.execute('SELECT id,kind,state,message,created FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 5',(uid,)).fetchall()
    snapshot = conn.execute('SELECT metadata,items FROM heat_boards WHERE uid=?',(uid,)).fetchone()
    active_manual = conn.execute(
        "SELECT id,kind,state,message,created FROM jobs WHERE uid=? AND slot IS NULL AND state IN ('queued','running') LIMIT 1",
        (uid,)).fetchone()
    active_job=conn.execute("SELECT id,kind,state,message,created FROM jobs WHERE uid=? AND state IN ('queued','running') ORDER BY state='running' DESC,kind='import' DESC,id LIMIT 1",(uid,)).fetchone()
    active_import=conn.execute("SELECT id,kind,state,message,created FROM jobs WHERE uid=? AND kind='import' AND state IN ('queued','running') LIMIT 1",(uid,)).fetchone()
    schedules = [dict(id=row['id'], options=strategy(json.loads(row['options'])), enabled=bool(row['enabled']))
                 for row in conn.execute('SELECT id,options,enabled FROM schedules WHERE uid=? ORDER BY rowid', (uid,))]
    options = json.loads(pref[0]) if pref else {}
    options = strategy(options)
    metadata = json.loads(snapshot['metadata']) if snapshot else None
    if metadata:
        metadata = {k: metadata[k] for k in ('source','captured','sort','account','partial') if k in metadata}
    sample_opts=sample_board.options(conn,uid,options)
    history_total=conn.execute("SELECT count(*) FROM sample_visible_history WHERE uid=? AND current=0",(uid,)).fetchone()[0]
    policy=conn.execute('SELECT rotation,last_account FROM selection_accounts WHERE uid=?',(uid,)).fetchone()
    result=dict(account_policy=dict(rotation=bool(policy['rotation']),last_account=policy['last_account']) if policy else dict(rotation=True,last_account=''),
                history_total=history_total,options=options,schedules=schedules,ranking_source=sitewide.view(options),sample_board=sample_board.board(conn,uid,sample_opts,page),
                sample_hold=next((r[0] for r in conn.execute('SELECT reason FROM sample_holds WHERE uid=?',(uid,))),None),
                sample_job=visible_job(conn.execute("SELECT id,kind,state,created,message FROM jobs WHERE uid=? AND kind='sample' ORDER BY id DESC LIMIT 1",(uid,)).fetchone()),
                pause=pause_info(conn,uid),verification_hold=verification_hold(conn,uid),active_manual=dict(active_manual) if active_manual else None,active_job=visible_job(active_job),
                active_import=visible_job(active_import),jobs=[visible_job(j) for j in jobs if j['kind'] not in ('search','verify')],
                ranked=[dict(item,file_evidence=evidence) for item in rank(json.loads(snapshot['items']) if snapshot else [], options)
                        if (evidence := cloud_delivery_evidence(item))],
                snapshot=metadata,
                imports=[dict(json.loads(r['body']),collected_at=r['collected_at']) for r in conn.execute('SELECT body,collected_at FROM products WHERE uid=? AND imported=1 ORDER BY rowid DESC LIMIT 100',(uid,))],
                listings=visible_listings(conn,uid),heat_history=opportunity.recent_growth(conn,uid,sample_opts,int(time.time()),PUBLISH_DATABASE))
    # 旧任务日志保留原文，展示本轮摘要时与升级后重新核对的入榜数一致。
    board,job=result['sample_board'],result['sample_job']
    if (job and job['state'] in ('done','partial') and board['collection_counts']
            and job['created']<=board['captured'] and conn.execute(
                'SELECT 1 FROM sample_duplicates WHERE uid=? AND seen=?',(uid,board['captured'])).fetchone()):
        summary=f"本轮新增入榜 {board['collection_counts']['ranked']} 件"
        for entry in [job,*result['jobs']]:
            if entry['id']==job['id']:
                entry['message']=re.sub(r'本轮新增入榜 \d+ 件',summary,entry['message'])
    # 页面仅展示已核验的品类。独立导入记录保留供用户管理。
    pool=list(explore.inventory(conn,uid,sample_opts))
    removed={r[0] for r in conn.execute('SELECT item FROM selection_removed WHERE uid=?',(uid,))}
    if removed:
        result['ranked']=[r for r in result['ranked'] if r['item_id'] not in removed]
        if result['ranking_source'].get('items'):
            result['ranking_source']=dict(result['ranking_source'],items=[r for r in result['ranking_source']['items'] if r['item_id'] not in removed])
    result['discovery']=dict(library=sum(not p['imported'] for p in pool),
        eligible=[p['item_id'] for p in pool],ignored=[p['item_id'] for p in pool if p['ignored']])
    result['diagnostics']=sample_board.diagnostics(conn,uid,result['sample_board']['captured'],int(time.time()))
    return result


def enqueue(conn,uid,kind,args,slot=None):
    try:
        conn.execute('INSERT INTO jobs(uid,kind,args,slot,created) VALUES(?,?,?,?,?)',
                     (uid,kind,json.dumps(args),slot,int(time.time())))
    except sqlite3.IntegrityError:
        if slot:return
        raise ValueError('当前已有任务，请等待其完成') from None
    WAKE.set()

def remove_failed_product(conn,uid,data):
    # 删除选品只改变当前用户的展示与复查范围，保留原批次、其他账号的发布关联和防重依据。
    key,target,batch=(data.get(field) for field in ('item','target','batch'))
    if not (isinstance(key,str) and ITEM.fullmatch(key) and isinstance(target,str) and target.isdigit()
            and isinstance(batch,str) and re.fullmatch(r'batch_[A-Za-z0-9_-]{1,120}',batch)):
        raise ValueError('请选择有效的发布失败商品')
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    linked=conn.execute('SELECT 1 FROM listings WHERE uid=? AND item=? AND target=? AND batch=?',
                        (uid,key,target,batch)).fetchone()
    if not linked:
        raise ValueError('发布关联已变化，请刷新后重试')
    # 来源、账号、批次和单行终态均从服务端核实。远端结果未知也只移除选品，绝不触发重试。
    with closing(sqlite3.connect(PUBLISH_DATABASE,uri=True,timeout=2)) as published:
        status=published.execute("""SELECT b.status,r.status,r.item_id FROM item_publish_batches b
            JOIN item_publish_batch_rows r ON r.batch_id=b.id
            WHERE b.user_id=? AND b.id=? AND b.total_count=1 AND r.cookie_id=?
            AND (SELECT count(*) FROM item_publish_batch_rows x WHERE x.batch_id=b.id)=1""",
            (uid,batch,target)).fetchone()
    if not status or status[0]!='failed' or status[1]!='failed' or status[2]:
        raise ValueError('仅可移除发布失败且未关联闲鱼商品的选品，请刷新状态')
    conn.execute('INSERT OR IGNORE INTO selection_removed VALUES(?,?,?,?,?)',(uid,key,target,batch,int(time.time())))
    conn.execute('UPDATE products SET imported=0 WHERE uid=? AND item=?',(uid,key))
    conn.execute('UPDATE heat_entities SET watched=0 WHERE uid=? AND item=?',(uid,key))
    return {'ok':True}


def action(conn,uid,data):
    act=data.get('action')
    if act=='remove_failed_product':
        return remove_failed_product(conn,uid,data)
    if act=='account_nicknames':
        # 兼容旧版账号详情用备注覆盖昵称的情况，只读当前登录用户的已同步资料。
        with closing(sqlite3.connect(PUBLISH_DATABASE,uri=True,timeout=2)) as published:
            # 旧版云服务仍使用原开关表单，读取时从独立的售出复查策略补回同一用户的实际状态。
            if published.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ydisks_sale_policy'").fetchone():
                rows=published.execute('''SELECT c.id,c.nickname,coalesce(p.enabled,0),coalesce(p.blocked,'')
                    FROM cookies c LEFT JOIN ydisks_sale_policy p ON p.account=c.id AND p.owner=c.user_id
                    WHERE c.user_id=?''',(uid,))
                return {'nicknames':[{'id':str(key),'nickname':(name or '').strip(),'auto_relist':bool(flag and not blocked)}
                                     for key,name,flag,blocked in rows]}
            rows=published.execute('SELECT id,nickname FROM cookies WHERE user_id=?',(uid,))
            return {'nicknames':[{'id':str(key),'nickname':(name or '').strip()} for key,name in rows]}
    if (act in ('bind','material_product','sitewide_product') or (act=='heat_watch' and data.get('selected'))) and isinstance(data.get('item'),str):
        if conn.execute('SELECT 1 FROM selection_removed WHERE uid=? AND item=?',(uid,data['item'])).fetchone():
            raise ValueError('该商品已从选品列表删除，请刷新')
    if act=='library':
        return explore.library(conn,uid,current_options(conn,uid),data.get('page',1))
    if act=='ignore':
        key=data.get('item')
        flag=data.get('ignored')
        if not isinstance(key,str) or not ITEM.fullmatch(key) or type(flag) is not bool:
            raise ValueError('无效的忽略操作')
        if flag:
            if not conn.execute('SELECT 1 FROM products WHERE uid=? AND item=?',(uid,key)).fetchone():
                raise ValueError('商品不存在')
            conn.execute('INSERT OR REPLACE INTO selection_ignored VALUES(?,?,?)',(uid,key,int(time.time())))
        else:
            conn.execute('DELETE FROM selection_ignored WHERE uid=? AND item=?',(uid,key))
        return {'ok':True}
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
        store_reading(conn,uid,item,board['as_of'],'全站来源',strategy(json.loads(pref[0]) if pref else {}))
        return {'product':item}
    if act=='resume_selection':
        if pause_info(conn,uid):
            raise ValueError('选品读取仍在暂停期')
        conn.execute('DELETE FROM selection_pause WHERE uid=? AND reason=?',(uid,STOP_REASONS['VERIFY_REQUIRED']))
        conn.execute("DELETE FROM sample_holds WHERE uid=? AND instr(reason,?)>0",(uid,STOP_REASONS['VERIFY_REQUIRED']))
        return {'ok':True}
    if act in ('sample','heat_review','import') and verification_hold(conn,uid):
        raise ValueError('闲鱼要求安全验证，选品读取暂停中，到期自动恢复')
    if act=='sample':
        opts=strategy(data.get('options',{}))
        if pause_info(conn,uid):
            raise ValueError('闲鱼当前限制读取，请查看页面提示')
        enqueue(conn,uid,'sample',dict(opts,account=requested_account(data)))
        conn.execute('INSERT OR REPLACE INTO sample_preferences VALUES(?,?)',(uid,json.dumps(opts)))
        return {'ok':True}
    if act=='account_rotation':
        rotation=data.get('rotation')
        if type(rotation) is not bool:
            raise ValueError('请选择有效采集方式')
        conn.execute('''INSERT INTO selection_accounts(uid,rotation,sample_seen) VALUES(?,?,'[]') ON CONFLICT(uid)
            DO UPDATE SET rotation=excluded.rotation,anchor='',last_account='',sample_seen='[]'
            WHERE selection_accounts.rotation!=excluded.rotation''',(uid,int(rotation)))
        return {'ok':True}
    if act=='today':
        published={r['item'] for r in listing_results(conn,uid)
                   if r.get('row_status')=='success' and r.get('target_item')}
        now=int(time.time())
        try:
            outcomes=trials.report(conn,uid,PUBLISH_DATABASE,now,7) if published else ()
        except sqlite3.Error:
            # 交易数据暂不可用时仅按真实热度和用户操作排名。
            outcomes=()
        return today.recommend(conn,uid,current_options(conn,uid),now,published,outcomes)
    if act=='trial_report':
        return {'rows':trials.report(conn,uid,PUBLISH_DATABASE,int(time.time()),data.get('days',7))}
    if act=='trial_cost':
        trials.save_cost(conn,uid,data.get('batch'),data.get('cost'))
        return {'ok':True}
    if act=='material_product':
        product_row = conn.execute('SELECT body FROM products WHERE uid=? AND item=?',(uid,data.get('item'))).fetchone()
        if not product_row:
            raise ValueError('请先从分享导入核验该商品')
        return {'product':json.loads(product_row[0])}
    if act in ('heat_watch','heat_enable','heat_review','heat_pause'):
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        if act=='heat_watch':
            heat_history.watch(conn,uid,data.get('item'),data.get('selected'))
        elif act=='heat_enable':
            heat_history.set_enabled(conn,uid,data.get('enabled'),int(time.time()))
        elif act=='heat_pause':
            # 暂停只作用于本用户已经提交的复查，未来定时排期独立保留。
            conn.execute("""UPDATE jobs SET args=json_set(args,'$.pause_requested',json('true')),
                message=CASE WHEN state='queued' THEN '已暂停复查' ELSE '正在暂停复查，保存当前批次后停止' END,
                state=CASE WHEN state='queued' THEN 'done' ELSE state END
                WHERE uid=? AND kind='review_heat' AND state IN ('queued','running')""",(uid,))
        elif heat_history.state(conn,uid,int(time.time()))['review_count']:
            enqueue(conn,uid,'review_heat',{'account':requested_account(data)})
        else:
            raise ValueError('暂无可复查的历史采集或观察商品')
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
        enqueue(conn,uid,act,{'text':text,'account':requested_account(data)})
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
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        return {'batch':trials.bind(conn,uid,item,target,batch,data)}
    else:raise ValueError('未知选品操作')
    return {'ok':True}

def requested_account(data):
    """兼容旧请求省略选择，显式标识只允许有限字符串，归属由主程序再次核对。"""
    account=data.get('account')
    if account is not None and (not isinstance(account,str) or not account.strip() or len(account)>128):
        raise ValueError('请选择有效采集账号')
    return account


def sample_turn(conn,uid,ordered,current,policy):
    """轮询只受账号顺序和已分配的采集任务影响，页面当前账号只决定起点。"""
    if not policy or not policy['rotation'] or policy['last_account'] not in ordered:
        return current,[current] if not policy or policy['rotation'] else []
    last=policy['last_account']
    if policy['sample_seen'] is None:
        # 旧日志倒序恢复最近连续不重复的采集账号。只核验真实任务的账号后缀，不使用请求账号。
        seen=[]
        for r in conn.execute("""SELECT sample_account,message FROM jobs WHERE uid=? AND kind='sample'
                 AND state IN ('done','partial') ORDER BY id DESC LIMIT ?""",(uid,len(ordered))):
            account=r['sample_account'] or r['message'].rpartition(' · 采集账号 ')[2]
            if not r['sample_account'] and ' · 采集账号 ' not in r['message']:
                break
            if account not in ordered:
                break
            if (not seen and account!=last) or account in seen:
                break
            seen.append(account)
        if not seen:
            seen=[last]
    else:
        seen=[a for a in json.loads(policy['sample_seen']) if a in ordered]
    if len(set(seen))==len(ordered):
        seen=[]
    i=ordered.index(last)+1
    selected=next(key for key in ordered[i:]+ordered[:i] if key not in seen)
    return selected,seen+[selected]


def collection_account(uid,requested=None,*,review=False):
    """按自定义顺序规划本次会话，定时复查独立推进持久化位置，任务内固定账号。"""
    current,ordered=read_platform(uid,mode='account_plan',requested_account=requested or '')
    if not isinstance(ordered,list) or not ordered or any(not isinstance(key,str) or not key for key in ordered) or current not in ordered or len(set(ordered))!=len(ordered):
        raise ValueError('采集账号列表不可用')
    if review:
        current=ordered[0]
    with db() as conn:
        # 与采集方式编辑串行，避免用旧策略推进新策略的轮询位置。
        conn.execute('BEGIN IMMEDIATE')
        policy=conn.execute('SELECT * FROM selection_accounts WHERE uid=?',(uid,)).fetchone()
        if not review:
            selected,seen=sample_turn(conn,uid,ordered,current,policy)
            conn.execute('''INSERT INTO selection_accounts(uid,rotation,anchor,last_account,sample_seen)
                VALUES(?,1,?,?,?) ON CONFLICT(uid) DO UPDATE SET anchor=excluded.anchor,
                last_account=excluded.last_account,sample_seen=excluded.sample_seen''',
                (uid,current,selected,json.dumps(seen)))
            return selected
        selected=current
        if policy and policy['review_anchor']==current and policy['last_review_account'] in ordered:
            selected=ordered[(ordered.index(policy['last_review_account'])+1)%len(ordered)]
        conn.execute('''INSERT INTO selection_accounts(uid,rotation,review_anchor,last_review_account) VALUES(?,1,?,?)
            ON CONFLICT(uid) DO UPDATE SET review_anchor=excluded.review_anchor,last_review_account=excluded.last_review_account''',
            (uid,current,selected))
    return selected


def current_options(conn,uid):
    pref=conn.execute('SELECT options FROM config WHERE uid=?',(uid,)).fetchone()
    return sample_board.options(conn,uid,strategy(json.loads(pref[0]) if pref else {}))


def store_reading(conn,uid,item,at,source,opts,imported=False,current=False,*,defer_prune=False):
    item=dict(item,detail_checked_at=at)
    evidence=sample_board.eligible_evidence(item,opts)
    if not evidence:
        # 价格策略控制新商品入榜。已归档数据继续记录真实价格和热度。
        archived=conn.execute('SELECT 1 FROM collection_history WHERE uid=? AND item=?',(uid,item['item_id'])).fetchone()
        existing=conn.execute('SELECT imported FROM products WHERE uid=? AND item=?',(uid,item['item_id'])).fetchone()
        if archived or imported or (existing and existing[0]):
            upsert(conn,uid,item,imported)
            if archived:
                sample_board.record(conn,uid,item,at,source,cloud_delivery_evidence(item),False)
            return bool(heat_history.observe(conn,uid,item,at,'import' if imported or (existing and existing[0]) else 'detail'))
        sample_board.discard(conn,uid,item['item_id'],protected_history)
        return False
    upsert(conn,uid,item,imported)
    sample_board.record(conn,uid,item,at,source,evidence,current)
    observed=bool(heat_history.observe(conn,uid,item,at,'detail'))
    # 采集换榜和多批复查结束后分别统一裁剪，避免先淘汰尚未更新的历史商品。
    if not current and not defer_prune:
        sample_board.prune_history(conn,uid,at,protected_history)
    return observed


def upsert(conn,uid,item,imported):
    # 入库时间由首次 INSERT 决定，复查、再次采集与重复导入只更新商品内容。
    conn.execute("""INSERT INTO products(uid,item,body,imported,collected_at) VALUES(?1,?2,?3,?4,
        nullif(coalesce((SELECT first_seen FROM collection_history WHERE uid=?1 AND item=?2),?5),0)) ON CONFLICT(uid,item) DO UPDATE SET
        body=excluded.body,imported=max(products.imported,excluded.imported)""",
        (uid,item['item_id'],json.dumps(item,ensure_ascii=False),int(imported),int(time.time())))
    if imported:
        # 用户再次主动分享同一商品时恢复选品。重新采集或后台复查不能撤销用户的删除。
        conn.execute('DELETE FROM selection_removed WHERE uid=? AND item=?',(uid,item['item_id']))
        heat_history.watch(conn,uid,item['item_id'],True,automatic=True)

def save_board(conn, uid, metadata, items):
    for detail in items:
        upsert(conn, uid, detail, False)
    conn.execute('INSERT OR REPLACE INTO heat_boards VALUES(?,?,?)',
                 (uid, json.dumps(metadata, ensure_ascii=False), json.dumps(items, ensure_ascii=False)))


def cache_detail(conn,uid,account,item):
    conn.execute('INSERT OR REPLACE INTO detail_cache VALUES(?,?,?,?,?)',
                 (uid,account,item['item_id'],item['detail_checked_at'],json.dumps(item,ensure_ascii=False)))

def release_expired_pause(conn,uid):
    # 仅解除当前用户已经到期的本地暂停，后续任务沿用原排期。
    now = int(time.time())
    row = conn.execute('SELECT reason,until FROM selection_pause WHERE uid=?',(uid,)).fetchone()
    if row and row['until'] > now:
        return
    if row:
        conn.execute('DELETE FROM sample_holds WHERE uid=? AND instr(reason,?)>0',(uid,row['reason']))
        conn.execute('DELETE FROM selection_pause WHERE uid=? AND until<=?',(uid,now))
    else:
        # 兼容旧版本仅保留安全验证标记、没有到期时间的记录。
        conn.execute('DELETE FROM sample_holds WHERE uid=? AND instr(reason,?)>0',(uid,STOP_REASONS['VERIFY_REQUIRED']))


def pause_info(conn,uid):
    release_expired_pause(conn,uid)
    row=conn.execute('SELECT reason,until FROM selection_pause WHERE uid=? AND until>?',(uid,int(time.time()))).fetchone()
    return dict(row) if row else None


def verification_hold(conn,uid):
    pause=pause_info(conn,uid)
    return bool(pause and pause['reason']==STOP_REASONS['VERIFY_REQUIRED'])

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
        raise ValueError('采集任务账号不一致，请重新提交')
    # 兼容旧读取器返回的完整列表。
    if isinstance(payload, list):
        return account, payload, None
    rows, code = payload['rows'], payload['stopped']
    if not isinstance(rows, list) or (code is not None and code not in STOP_REASONS):
        raise ValueError('读取批次响应无效')
    return account, rows, stop_message(uid,code,stage) if code else None


def review_pause_requested(uid, job_id):
    # 每个批次边界重新读取本用户当前任务的暂停标记。
    if job_id is None:
        return False
    with db() as conn:
        row=conn.execute("SELECT json_extract(args,'$.pause_requested') FROM jobs WHERE id=? AND uid=? AND kind='review_heat'",
                         (job_id,uid)).fetchone()
        return bool(row and row[0])


def review_heat(uid, scheduled, job_id=None, account=None):
    with db() as conn:
        if scheduled and not conn.execute('SELECT 1 FROM heat_tracking WHERE uid=? AND enabled=1',(uid,)).fetchone():
            return '定时复查已暂停', 'done'
        paused=paused_message(uid,'商品复查')
        if paused:return paused,'blocked'
        now=int(time.time())
        ids = [row[0] for row in conn.execute("""SELECT candidates.item FROM (
            SELECT item FROM sample_visible_history WHERE uid=?1 UNION
            SELECT item FROM products WHERE uid=?1 AND imported=1
        ) candidates LEFT JOIN heat_entities e ON e.uid=?1 AND e.item=candidates.item
          LEFT JOIN heat_reviewed r ON r.uid=?1 AND r.item=candidates.item
          LEFT JOIN products p ON p.uid=?1 AND p.item=candidates.item
          LEFT JOIN heat_attempts a ON a.uid=?1 AND a.item=candidates.item
          WHERE NOT ?2 OR coalesce(r.at,0)<=?3 OR a.state IN ('pending','missing','partial')
          ORDER BY CASE a.state WHEN 'pending' THEN 0 WHEN 'missing' THEN 1 WHEN 'partial' THEN 2 ELSE 3 END,
              coalesce(a.at,0) / 86400, coalesce(r.at,0) / 86400, (p.imported AND (json_extract(p.body,'$.detail_checked_at') IS NULL
              OR json_extract(p.body,'$.want_count') IS NULL OR json_extract(p.body,'$.collect_count') IS NULL
              OR json_extract(p.body,'$.browse_count') IS NULL)) DESC,
              coalesce(e.watched,0) DESC,coalesce(r.at,0),candidates.item""",(uid,scheduled,now-REVIEW_INTERVAL))]
        opts=current_options(conn,uid)
    if not ids:return '本次没有待复查商品','done'
    if review_pause_requested(uid,job_id):
        return '已暂停复查','done'
    if scheduled:
        account=collection_account(uid,review=True)
    with db() as conn:
        # 先持久化本次范围。暂停和意外退出后，未提交的尾部优先于上次已读项。
        conn.executemany("""INSERT INTO heat_attempts(uid,item,state) VALUES(?,?,'pending')
            ON CONFLICT(uid,item) DO UPDATE SET state='pending'""",[(uid,key) for key in ids])
        message=f'已记录 0/{len(ids)} 件商品 · 正在读取商品详情'
        if account:
            message+=' · 复查账号 '+account
        conn.execute("UPDATE jobs SET message=? WHERE id=? AND uid=?",(message,job_id,uid))
    stopped = None
    recorded = 0
    returned = 0
    incomplete = 0
    submitted = 0
    # 本次计划覆盖全部候选，仅以小批限制单次浏览器占用和暂停延迟。
    for start in range(0,len(ids),REVIEW_BATCH_SIZE):
        if review_pause_requested(uid,job_id):
            stopped='已暂停复查'
            break
        batch = ids[start:start+REVIEW_BATCH_SIZE]
        try:
            account, rows, stopped = read_batch(uid,mode='detail_batch',ids=batch,expected_account=account,spaced=True)
        except BatchTimeout:
            stopped = '本次复查超时'
            rows = []
        with db() as conn:
            captured = int(time.time())
            saved = []
            responses = {row['item_id']:row for row in rows}
            submitted += len(batch)
            returned += len(responses)
            outcomes = dict.fromkeys(batch,'missing')
            for row in responses.values():
                if row['item_id'] not in batch:
                    raise ValueError('复查商品 ID 不匹配')
                key=row['item_id']
                if row.get('status') not in ('在线','在售'):
                    conn.execute('UPDATE heat_entities SET available=0 WHERE uid=? AND item=?',(uid,key))
                    continue
                if not any(heat_history.exact(row.get(k)) is not None for k in HEAT_METRICS):
                    continue
                if store_reading(conn,uid,row,captured,'定时复查' if scheduled else '手动复查',opts,defer_prune=True):
                    recorded += 1
                    saved.append(key)
                    partial=any(heat_history.exact(row.get(k)) is None for k in HEAT_METRICS)
                    incomplete+=int(partial)
                    outcomes[key]='partial' if partial else 'complete'
            conn.executemany('UPDATE heat_attempts SET at=?,state=? WHERE uid=? AND item=?',
                             [(captured,result,uid,key) for key,result in outcomes.items()])
            conn.executemany('''INSERT OR REPLACE INTO heat_reviewed(uid,item,at)
                SELECT ?1,?2,?3 WHERE EXISTS(SELECT 1 FROM collection_history WHERE uid=?1 AND item=?2)
                OR EXISTS(SELECT 1 FROM heat_entities WHERE uid=?1 AND item=?2 AND watched=1)
                OR EXISTS(SELECT 1 FROM products WHERE uid=?1 AND item=?2 AND imported=1)''',
                [(uid,key,captured) for key in saved])
            message=f'已记录 {recorded}/{len(ids)} 件商品 · 已提交 {start+len(batch)} 件'
            if account:
                message+=' · 复查账号 '+account
            conn.execute('UPDATE jobs SET message=? WHERE id=? AND uid=?',(message,job_id,uid))
        if not stopped and review_pause_requested(uid,job_id):
            stopped='已暂停复查'
        if stopped:
            break
        if start+REVIEW_BATCH_SIZE < len(ids):
            time.sleep(3)
    if not stopped and submitted == len(ids) and recorded:
        with db() as conn:
            end = int(time.time())
            sample_board.prune_history(conn,uid,end,protected_history)
            opportunity.prioritize(conn,uid,opts,end,opportunity.shop(PUBLISH_DATABASE,uid,end))
    message = f'已记录 {recorded}/{len(ids)} 件商品'
    if stopped:
        message += ' · '+stopped
    if submitted<len(ids):
        message += f' · {len(ids)-submitted} 件尚未提交'
    if returned<submitted:
        message += f' · {submitted-returned} 件未返回商品详情'
    if incomplete:
        message += f' · {incomplete} 件指标不全，下次优先补取'
    if returned>recorded:
        message += f' · {returned-recorded} 件未返回可记录的热度指标'
    if account:
        message += ' · 复查账号 '+account
    status = 'done' if recorded==len(ids) or stopped=='已暂停复查' else ('partial' if recorded else 'blocked')
    return message,status


def collect_sample(uid,opts,account=None):
    # 采集只发现新商品，现有商品的指标由复查统一刷新。
    with db() as conn:
        now=int(time.time())
        try:
            outcomes=trials.report(conn,uid,PUBLISH_DATABASE,now,30)
        except sqlite3.Error:
            outcomes=()
        paid,proven,familiar=explore.demand(conn,uid,outcomes)
        shares,quality=explore.feedback(conn,uid,opts,now)
        shop=opportunity.shop(PUBLISH_DATABASE,uid,now)
        signals=opportunity.market(conn,uid,opts,now,shop)
        queries=opportunity.terms(conn,uid,now,signals,shop)
        seeds=explore.seeds(conn,uid,opts,now,paid,proven,quality,shop,signals)
    # 在同一会话覆盖不同方向，一旦受限，整轮停止，不切换账号。
    extra={'explore':seeds[0] if len(seeds)==1 else seeds} if seeds else {}
    if queries:
        extra['queries']=queries
    account,cards,stop=read_batch(uid,mode='recommendations',expected_account=account,**extra)
    if stop:
        with db() as conn:
            conn.execute('INSERT OR REPLACE INTO sample_holds VALUES(?,?)',(uid,stop))
        return stop,'blocked'
    with db() as conn:
        duplicates=[]
        cards=[card for card in cards if card['item_id'] not in shop.items]
        ids,fingerprints,stats=sample_board.detail_plan(conn,uid,cards,opts,int(time.time()),peers=duplicates)
        peers=opportunity.controls(conn,uid,opts,now,duplicates,shop)
        ids,origins=explore.plan(cards,[k for k in ids if k not in peers],opts,proven,familiar,shares,
                                 len(seeds),query_count=len(queries),peer_count=len(peers),signals=signals)
        opportunity.record_queries(conn,uid,now,queries)
        if seeds:
            seller=sum(c.get('origin')=='seller' for c in cards)
            related=sum(c.get('origin')=='related' for c in cards)
            for seed in seeds:
                group=[c for c in cards if c.get('lead')==seed['seller'] or len(seeds)==1]
                conn.execute('INSERT OR REPLACE INTO selection_probes VALUES(?,?,?,?,?,?)',
                             (uid,seed['seller'],seed['item'],int(time.time()),
                              sum(c.get('origin')=='seller' for c in group),
                              sum(c.get('origin')=='related' for c in group)))
    details=[]
    comparisons=[]
    # 对照链接只供后台比较，不影响用户可见的新商品详情计数。
    requested=ids+peers
    for start in range(0,len(requested),sample_board.DETAIL_BATCH_SIZE):
        batch=requested[start:start+sample_board.DETAIL_BATCH_SIZE]
        time.sleep(3)
        try:
            account,rows,stop=read_batch(uid,mode='detail_batch',expected_account=account,ids=batch,spaced=True)
        except BatchTimeout:
            stop='本次采集详情读取超时'
            break
        if any(item['item_id'] not in batch for item in rows):
            raise ValueError('推荐商品 ID 不匹配')
        for key,item in {item['item_id']:item for item in rows}.items():
            (comparisons if key in peers else details).append(item)
        with db() as conn:
            conn.execute("UPDATE jobs SET message=? WHERE uid=? AND kind='sample' AND state='running'",
                         (f"采集账号 {account} · 多来源去重 {stats['homepage']} 件，已读取详情 {len(details)}/{len(ids)} 件",uid))
        if stop:
            break
    captured=int(time.time())
    with db() as conn:
        for row in comparisons:
            if sample_board.eligible_evidence(row,opts):
                opportunity.observe_peer(conn,uid,row,captured,shop)
            else:
                conn.execute('DELETE FROM selection_peer WHERE uid=? AND item=?',(uid,row['item_id']))
        # 成功空轮和已取回的部分结果原子换榜，读取失败时保留上一轮。
        if not ids or details:
            conn.execute('UPDATE collection_history SET current=0 WHERE uid=? AND current=1',(uid,))
            conn.execute('INSERT OR REPLACE INTO sample_status VALUES(?,?)',(uid,captured))
            conn.execute('DELETE FROM sample_recent WHERE uid=? AND checked<=?',(uid,captured-sample_board.RECHECK_AFTER))
            candidates=[]
            def defer(key):
                conn.execute('INSERT OR REPLACE INTO sample_recent VALUES(?,?,?,?)',
                             (uid,key,fingerprints[key],captured))
            for item in details:
                if shop.owns(item):
                    defer(item['item_id'])
                    continue
                evidence,reason=sample_board.screen(item,opts)
                if evidence:
                    candidates.append(item)
                else:
                    stats[reason]+=1
                    defer(item['item_id'])
            # 同事务复核历史和新详情，拒绝项不写入商品、观测、来源或下轮历史。
            for item,original in sample_board.distinct_details(conn,uid,opts,candidates):
                if original:
                    opportunity.observe_peer(conn,uid,item,captured,shop)
                    defer(item['item_id'])
                    continue
                if item.get(opts['sort']) is None:
                    stats['missing']+=1
                item['detail_checked_at']=captured
                source=origins[item['item_id']]
                store_reading(conn,uid,item,captured,source,opts,current=True)
                conn.execute('INSERT OR IGNORE INTO selection_origins VALUES(?,?,?,?)',(uid,item['item_id'],source,captured))
            sample_board.prune_history(conn,uid,captured,protected_history)
            opportunity.prioritize(conn,uid,opts,captured,shop)
        if stop and stop!='本次采集详情读取超时':
            conn.execute('INSERT OR REPLACE INTO sample_holds VALUES(?,?)',(uid,stop))
        else:
            conn.execute('DELETE FROM sample_holds WHERE uid=?',(uid,))
        ranked_ids=set()
        summary=sample_board.board(conn,uid,opts,ranked_ids=ranked_ids)
        if not ids or details:
            opportunity.outcomes(conn,uid,PUBLISH_DATABASE,captured,ranked_ids)
            # 与榜单及采集时间同事务保存原始筛选数量，失败时沿用原榜对应的统计。
            conn.execute('INSERT OR REPLACE INTO sample_collection_counts VALUES(?,?,?,?,?,?)',
                         (uid,captured,stats['homepage'],len(ids),len(details),summary['eligible']-summary['missing']))
        ranked=summary['eligible']-summary['missing'] if not ids or details else 0
        explore.save_feedback(conn,uid,opts,captured,cards,details,ranked_ids)
        conn.execute('DELETE FROM sample_diagnostics WHERE uid=? AND seen<?',(uid,captured-7*86400))
        conn.execute('''INSERT INTO sample_diagnostics(uid,account,seen,homepage,archived,recent,details,
            unavailable,price,delivery,missing,ranked) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            (uid,account or '',captured,stats['homepage'],stats['archived'],stats['recent'],len(details),
             stats['unavailable'],stats['price'],stats['delivery'],stats['missing'],ranked))
    message=f"首页去重 {stats['homepage']} 件，实读详情 {len(details)} 件，本轮新增入榜 {ranked} 件"
    if seeds:
        message+=f'（含卖家主页 {seller} 件、商品关联 {related} 件）'
        message=message.replace('首页去重','合计去重')
        message+=' · '+ '，'.join(label+'核验 '+str(sum(origins[r['item_id']]==label for r in details))+' 件'
                                   for label in explore.SOURCES.values())
    if queries:
        message+=f" · 主题拓展 {len(queries)} 个，核验 {sum(origins[r['item_id']]=='主题拓展' for r in details)} 件"
    if len(details)<len(ids):
        message+=f'，详情未获取 {len(ids)-len(details)} 件'
    if details:
        message+=' · 已读详情已完成筛选'
    if stop:
        return message+' · '+stop,'partial' if cards or details else 'blocked'
    if ids and len(details)!=len(ids):
        return message+' · 部分详情未返回','partial'
    return message,'done'


def run_job(job):
    uid=job['uid']
    opts=json.loads(job['args'])
    if job['kind']=='sample':
        paused=paused_message(uid,'首页采集')
        if paused:return paused,'blocked'
        account=collection_account(uid,opts.get('account'))
        with db() as conn:
            conn.execute("UPDATE jobs SET sample_account=?,message=? WHERE id=? AND uid=? AND kind='sample'",
                         (account,'采集账号 '+account+' · 正在读取首页',job['id'],uid))
        message,status=collect_sample(uid,strategy(opts),account)
        return message+' · 采集账号 '+account,status
    if job['kind']=='sitewide':
        board=sitewide.view(opts)
        if not board['available'] or board['missing']:
            return board['reason'],'blocked'
        with db() as conn:
            for item in board['items']:
                store_reading(conn,uid,item,board['as_of'],'全站来源',strategy(opts))
        return f"价格范围内 {board['eligible']} 件，已记录前 {len(board['items'])} 件",'done'
    if job['kind']=='review_heat':
        return review_heat(uid,bool(job['slot']),job['id'],opts.get('account'))
    if job['kind']=='import':
        paused=paused_message(uid,'分享详情')
        if paused:return paused,'blocked'
        item=resolve(opts['text'])
        try:
            account,raw=read_platform(uid,mode='item',item=item,requested_account=opts.get('account') or '')
        except PlatformStop as exc:
            return stop_message(uid,exc.code,'分享详情'),'blocked'
        detail=product(raw,item)
        with db() as conn:
            at=int(time.time())
            detail['detail_checked_at']=at
            store_reading(conn,uid,detail,at,'分享导入',current_options(conn,uid),imported=True)
        missing=[label for key,label in zip(HEAT_METRICS,('想要','收藏','浏览')) if detail[key] is None]
        if missing:
            return '已导入商品 · 闲鱼未返回'+'、'.join(missing)+'，下次复查优先补取','partial'
        return '已导入商品和卖家链接 · 检索账号 '+account, 'done'
    return RANKING_UNAVAILABLE, 'blocked'


def schedule(conn,now):
    # 和任务编辑/暂停互斥，预定一小时内补入队，使用原排期作为唯一触发标识。
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    for uid,slot in heat_history.due(conn,now):
        if not pause_info(conn,uid) and not verification_hold(conn,uid):
            enqueue(conn,uid,'review_heat',{},slot)
    default_kind='sitewide' if sitewide.CATALOG.is_file() else 'sample'
    for uid, task, raw in conn.execute('SELECT uid,id,options FROM schedules WHERE enabled=1'):
        stored=json.loads(raw)
        kind='sample' if stored.get('scope')=='sample' else default_kind
        opts=strategy(stored)
        hour,minute=map(int,opts['at'].split(':'))
        scheduled=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if now.weekday() in opts['weekdays'] and 0<=(now-scheduled).total_seconds()<3600:
            if kind=='sample' and (pause_info(conn,uid) or verification_hold(conn,uid) or conn.execute('SELECT 1 FROM sample_holds WHERE uid=?',(uid,)).fetchone()):
                continue
            slot=kind+' '+task+' '+scheduled.strftime('%Y-%m-%d %H:%M')
            enqueue(conn,uid,kind,opts,slot)


def scheduler():
    while True:
        with db() as conn:schedule(conn,dt.datetime.now(SHANGHAI))
        time.sleep(10)

def claim_job(conn):
    # 单个 worker 在任务边界优先领取分享导入，运行中的浏览器任务自然结束。
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    job=conn.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY kind='import' DESC,id LIMIT 1").fetchone()
    if job:
        conn.execute("UPDATE jobs SET state='running' WHERE id=?",(job['id'],))
    return job


def worker():
    while True:
        with db() as conn:
            job=claim_job(conn)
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
            heat_history.prune_samples(conn,job['uid'],int(time.time())-30*heat_history.DAY)
            conn.execute("DELETE FROM jobs WHERE uid=? AND id NOT IN (SELECT id FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 100) AND created<?",
                         (job['uid'],job['uid'],int(time.time())-86400))

# 网页代理只转发前 2 MiB。大榜单去掉旧版重复行，并为后续增长预留空间。
RESPONSE_LIMIT = 2 << 20


def compact_heat(heat):
    """每件商品只传一次基本信息。各窗口独立保留排序、净增和时间区间。"""
    compact = {k: v for k, v in heat.items() if k != 'rising_windows'}
    if '1' not in heat.get('windows', {}):
        return compact

    def preview(row):
        # 升温榜只用主图。发布从 material_product 取完整详情，导入列表不裁剪。
        return dict(row, images=row['images'][:1]) if row.get('images') else row

    day = [preview(row) for row in heat['windows']['1']]
    by_item = {row['item']: row for row in day}
    windows = {'1': day}
    shared = {}
    for days, rows in heat['windows'].items():
        if days == '1':
            continue
        if any(row['item'] not in by_item for row in rows):
            windows[days] = [preview(row) for row in rows]
            continue
        shared[days] = []
        for row in rows:
            base = by_item[row['item']]
            # 缺少起点时必须发送空 change，绝不能继承日窗口净增。
            shared[days].append({k: v for k, v in preview(row).items()
                                 if k in ('item', 'change') or k not in base or base[k] != v})
    return dict(compact, windows=windows, window_rows=shared)


def encode_response(data):
    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()

    heat = data.get('heat_history') if isinstance(data, dict) else None
    if heat and heat.get('history_ids'):
        # 大名单直接按共享格式序列化，避免轮询时先拼出一份数兆的旧格式。
        if len(heat.get('windows', {}).get('1', ())) >= 250:
            return encode(dict(data, heat_history=compact_heat(heat)))
        payload = encode(data)
        if len(payload) > RESPONSE_LIMIT:
            return encode(dict(data, heat_history=compact_heat(heat)))
        return payload
    return encode(data)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def answer(self,code,data):
        payload=encode_response(data)
        if len(payload) > RESPONSE_LIMIT:
            # 代理截断后仍会返回成功状态，必须在写响应头之前给出有效的 JSON 错误。
            code = 502
            payload = encode_response({'message': '选品响应超过传输上限，请联系管理员检查数据量'})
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
