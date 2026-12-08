"""在本地 SQLite 记录搜索词及卡片热度，为下一轮自动发现选词。"""
import json
import re
import unicodedata
from collections import Counter

from market import CATEGORIES, PHYSICAL, SERVICE_OFFER, SERVICE_TITLE, NEGATED_PHYSICAL, money, search_wants, file_evidence, within_price

# 场景词仅作探索起点；搜索历史和标题取词均来自同一用户、同一价格范围的实际返回。
SCENES = {
    '软件工具': ('批量重命名 工具 安装包','图片压缩 离线工具','PDF 批处理 小工具','文件整理 脚本','开源插件 安装包'),
    'AI 素材': ('ComfyUI 工作流 JSON','AI 绘画 提示词文件','LoRA 模型文件','AI 视频 工作流文件','提示词手册 PDF'),
    '电子书': ('电子书 EPUB','公版文学 电子书','自然观察 手册 PDF','旅行随笔 电子书','绘画入门 电子书'),
    '跨领域探索': ('可下载 源文件','数字下载 文件包','可打印 PDF','电子版 网盘分享','3D打印 STL','网盘 素材包'),
    '设计素材': ('婚礼请柬 电子模板', '手机壁纸 原创', '节日手抄报 模板', '手帐贴纸 PNG', '菜单排版 PSD'),
    '学习资料': ('年会游戏PPT', '亲子识字卡 可打印', '英语自然拼读 练习册', '幼儿园活动 课件', '科学实验 记录表'),
    '数码模板': ('宠物喂养 打卡表', '家庭记账 模板', '婚礼筹备 清单', '读书笔记 电子模板', '自律打卡 电子手账'),
    '手工图纸': ('编织图解', '纸雕灯 图纸', '十字绣 电子图纸', '玩偶纸样 PDF', '立体贺卡 图纸'),
    '摄影后期': ('摄影摆姿图解', '人像调色 预设', '旅行相册 模板', '美食摄影 布光图', '短视频转场 素材'),
    '生活指南': ('旅行攻略 自由行 PDF', '摆摊小吃配方', '露营装备 清单', '家庭收纳 可打印', '便当食谱 电子版'),
    '音乐与音效': ('指弹吉他谱 PDF', '环境音效 WAV', '尤克里里 曲谱', '鼓谱 电子版', '播客音效 素材'),
    '游戏素材': ('像素游戏 素材包', '跑团 人物卡 模板', '桌游卡牌 可打印', '游戏地图 素材包', '游戏角色立绘 PNG'),
}
# 小主题集也按轮分配来源；全部主题每轮恰有三个复查、三个标题、两个探索名额。
SLOTS = ('scene','history','title','history','title','scene','history','title')
SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_terms(
 uid INTEGER NOT NULL, budget TEXT NOT NULL, topic TEXT NOT NULL, term TEXT NOT NULL,
 used INTEGER NOT NULL DEFAULT 0, observed INTEGER NOT NULL DEFAULT 0,
 support INTEGER NOT NULL DEFAULT 0, sellers INTEGER NOT NULL DEFAULT 0,
 title_heat INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(uid,budget,topic,term));
"""
# 优先使用标题中明确命名的文件、模板、曲谱、图纸等，避免整段卖家文案进入下次查询。
SUFFIX = re.compile(r'([一-鿿A-Za-z0-9]{2,12}(?:\s*(?:PPTX?|PDF|PSD|SVG|WAV|PNG|XLSX?|EPUB|MOBI|STL|JSON|GGUF)(?![a-z0-9])|工作流|电子书|安装包|插件包|提示词|模型文件|源文件|素材库|图纸|纸样|图解|模板|课件|存档|吉他谱|钢琴谱|曲谱|简谱|食谱|配方|预设|音效|素材包|记录表|打卡表|清单|练习册|攻略))', re.I)
AD_COPY = re.compile(r'自动发货|自动秒发|虚拟商品|电子版|电子文件|高清无水印|可打印|可编辑|全套|精选|最新|独家|原创|高清|合集|秒发|整套|\d+(?:万|套|款|张|份|页|G|GB)',re.I)
GENERIC = {'电子','可改','下载','文件','资料','通用','网盘','链接','分享','打包','不限','批发'}


def budget_key(opts):
    return '|'.join(format(money(opts[k]).normalize(),'f') if opts[k] else '' for k in ('minimum','maximum'))


def title_terms(title):
    cleaned = AD_COPY.sub(' ', unicodedata.normalize('NFKC',title[:160]))
    terms = []
    for match in SUFFIX.finditer(cleaned):
        term = ' '.join(match[1].split())
        if not any(term.startswith(word) for word in GENERIC) and not re.search(r'\d{5}',term):
            terms.append(term)
    return terms[:3]


def make_plan(conn, uid, opts):
    """预留本轮搜索词。同一事务内选词并记轮次，任务重启后仍能轮换。"""
    if opts['keyword'].strip():
        return [dict(term=opts['keyword'].strip(),source='custom')]
    budget, topics = budget_key(opts), opts['topics']
    conn.execute('BEGIN IMMEDIATE')
    # 历史标题词在多数轮次内没有再搜索或观测，清理以限制长期存储。
    last_turn = conn.execute('SELECT COALESCE(MAX(used),0) FROM discovery_terms WHERE uid=? AND budget=?',(uid,budget)).fetchone()[0]
    conn.execute('DELETE FROM discovery_terms WHERE uid=? AND budget=? AND MAX(used,observed)<?',(uid,budget,last_turn-48))
    rows = list(conn.execute('SELECT * FROM discovery_terms WHERE uid=? AND budget=?',(uid,budget)))
    turn = last_turn + 1
    observed = {(r['topic'],r['term']): r for r in rows}
    pools = {'history':[], 'title':[], 'scene':[]}
    topic_last_used = Counter()
    for row in rows:
        topic_last_used[row['topic']] = max(topic_last_used[row['topic']],row['used'])
    for topic in topics:
        for term in dict.fromkeys((*SCENES[topic],CATEGORIES[topic])):
            pools['scene'].append((topic,term))
    # 用已核验虚拟商品的实际发布类目发起跨领域搜索；宽泛服务类目不单独作为关键词。
    product_categories = set()
    if '跨领域探索' in topics:
        products = conn.execute(
            'SELECT body FROM products WHERE uid=? ORDER BY rowid DESC LIMIT 200',(uid,))
        for row in products:
            item = json.loads(row[0])
            category = str(item.get('category') or '').strip()
            if (2 <= len(category) <= 32 and category not in ('其他','其他服务','其它','其他商品')
                    and within_price(item,opts) and file_evidence(item)):
                product_categories.add(('跨领域探索',category))
        pools['scene'] = sorted(product_categories) + pools['scene']
    for key,r in observed.items():
        if key[0] not in topics or r['observed'] < max(1,turn-24):
            continue
        if r['support']>0 and r['sellers']>=2:
            pools['history'].append(key)
        if r['used']==0 and r['title_heat']>0:
            pools['title'].append(key)
    plan, terms, counts = [], set(), Counter()
    limit = min(8,len(topics))
    for i in range(limit):
        slot = SLOTS[((turn-1)*limit+i)%len(SLOTS)]
        # 没有足够历史时由场景词补位。轮次、同轮主题分布和支持热度共同决定优先级。
        for source in dict.fromkeys((slot,'scene','title','history')):
            eligible = [k for k in pools[source] if k[1].casefold() not in terms]
            if not eligible:
                continue
            def priority(key):
                r = observed.get(key,{})
                last = r['used'] if r else 0
                heat = (r['support'] if source=='history' else r['title_heat']) if r and source!='scene' else 0
                return (counts[key[0]],topic_last_used[key[0]] if source=='scene' else 0,last,-heat)
            topic,term = min(eligible,key=priority)
            origin = 'category' if source=='scene' and (topic,term) in product_categories else source
            plan.append(dict(topic=topic,term=term,source=origin))
            counts[topic]+=1
            terms.add(term.casefold())
            conn.execute("""INSERT INTO discovery_terms(uid,budget,topic,term,used) VALUES(?,?,?,?,?)
                ON CONFLICT(uid,budget,topic,term) DO UPDATE SET used=excluded.used""",(uid,budget,topic,term,turn))
            break
    return plan


def learn(conn, uid, opts, entry, cards):
    """保留每个卖家最高的想要数，用第二高值衡量多卖家的需求迹象。"""
    budget,topic = budget_key(opts),entry['topic']
    key = (uid,budget,topic,entry['term'])
    turn = conn.execute('SELECT used FROM discovery_terms WHERE uid=? AND budget=? AND topic=? AND term=?',key).fetchone()[0]
    sellers, suggestions = {}, {}
    for card in cards:
        title = NEGATED_PHYSICAL.sub('',str(card.get('title') or ''))
        wants = search_wants(card)
        if wants<=0 or not title or PHYSICAL.search(title) or SERVICE_OFFER.search(title) or SERVICE_TITLE.search(title):
            continue
        seller = str(card.get('seller_nick') or '').strip()
        if seller:
            sellers[seller] = max(wants,sellers.get(seller,0))
        for term in title_terms(title):
            if term.casefold()!=entry['term'].casefold():
                suggestions[term] = max(wants,suggestions.get(term,0))
    scores = sorted(sellers.values(),reverse=True)
    conn.execute("""UPDATE discovery_terms SET observed=?, support=?, sellers=?
        WHERE uid=? AND budget=? AND topic=? AND term=?""",(turn,scores[1] if len(scores)>=2 else 0,len(scores),*key))
    for term,heat in sorted(suggestions.items(),key=lambda pair:-pair[1])[:5]:
        conn.execute("""INSERT INTO discovery_terms(uid,budget,topic,term,observed,title_heat)
            VALUES(?,?,?,?,?,?) ON CONFLICT(uid,budget,topic,term) DO UPDATE SET
            observed=CASE WHEN used=0 THEN excluded.observed ELSE observed END,title_heat=excluded.title_heat""",
            (uid,budget,topic,term,turn,heat))
    conn.execute("""DELETE FROM discovery_terms WHERE uid=? AND budget=? AND topic=? AND used=0
        AND rowid NOT IN (SELECT rowid FROM discovery_terms WHERE uid=? AND budget=? AND topic=?
        AND used=0 ORDER BY observed DESC,title_heat DESC,term LIMIT 40)""",(uid,budget,topic,uid,budget,topic))
    return dict(sellers=len(scores), top_wants=scores[:3])
