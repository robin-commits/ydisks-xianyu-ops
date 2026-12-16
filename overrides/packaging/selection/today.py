"""只用本地实测的连续日读数，按当前用户的有效网盘商品计算今日推荐。"""
import json
import re
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict

from heat_history import DAY, FRESH, TOLERANCE
from market import HEAT_METRICS
from sample_board import eligible_evidence

WEIGHTS = dict(wants=35, acceleration=20, streak=15, collections=15, intent=10, total=5)
MAX_DAYS = 7
LIMIT = 10


def features(samples, now):
    if not samples or not 0 <= now-samples[-1]['at'] <= FRESH:
        return None
    latest = samples[-1]
    if latest['want_count'] is None:
        return None
    daily = [latest]
    for day in range(1, MAX_DAYS+1):
        target = latest['at']-day*DAY
        previous = min((s for s in samples if s['want_count'] is not None
                        and abs(s['at']-target) <= TOLERANCE
                        and abs(daily[-1]['at']-s['at']-DAY) <= TOLERANCE),
                       key=lambda s:(abs(s['at']-target),-s['at']),default=None)
        if previous is None:
            break
        daily.append(previous)
    if len(daily) < 2:
        return None
    changes = [a['want_count']-b['want_count'] for a,b in zip(daily,daily[1:])]
    streak = 0
    for growth in changes:
        if growth <= 0:
            break
        streak += 1
    # 所有增量共享同一对观测时间，缺数据时不能拿另一天的浏览量做分母。
    def delta(metric):
        start, end = daily[1][metric], latest[metric]
        return end-start if start is not None and end is not None else None
    views = delta('browse_count')
    return dict(wants=changes[0],acceleration=changes[0]-changes[1] if len(changes)>1 else None,
                streak=streak,collections=delta('collect_count'),views=views,
                intent=changes[0]/views if views and views>0 else None,
                total=latest['want_count'],start=daily[1]['at'],end=latest['at'])


def rank(items, limit=LIMIT):
    # 每项以同池正值的百分位折算，平分同分，负值或缺失不贡献分数。
    scales = {key:sorted(row['trend'][key] for row in items if (row['trend'][key] or 0)>0)
              for key in WEIGHTS}
    for row in items:
        trend = row['trend']
        score = sum(weight*bisect_right(scales[key],trend[key])/len(scales[key])
                    for key,weight in WEIGHTS.items() if (trend[key] or 0)>0)
        trend['score'] = round(score,1)
    items.sort(key=lambda r:(-r['trend']['score'],-r['trend']['wants'],-r['trend']['end'],r['item_id']))
    return items[:limit]


# 使用领域词与标题字对判断相似度，未命中预设词的用途也能入选。
DOMAINS = {
    '设计制图':r'图纸|建模|cad|3d打印|sketchup|装修|户型',
    '手工':r'手工|拼豆|钩针|纸样|裁剪|编织',
    '办公':r'excel|ppt|表格|财务|办公|简历|报表|合同',
    '影像':r'摄影|滤镜|调色|剪辑|视频素材|预设|转场',
    '学习':r'试题|题库|考研|考试|课件|教案|练习册|备考',
    '音乐':r'吉他|钢琴|曲谱|简谱|音效|伴奏',
    '软件':r'插件|安装包|脚本|工作流|源代码|源码',
    '游戏':r'存档|游戏|攻略|模组',
    '餐饮':r'食谱|菜谱|配方|烘焙',
}
def identity(title):
    text=unicodedata.normalize('NFKC',title[:160]).casefold()
    text=re.sub(r'百度网盘|自动发货|电子版|虚拟商品|秒发|高清|最新|全套|合集|无水印|免费下载|[\W_]+','',text)
    domain=next((d for d,pattern in DOMAINS.items() if re.search(pattern,text)),None)
    grams=set(text[i:i+2] for i in range(len(text)-1))
    return text,domain,grams

def similar(a,b):
    if a[0]==b[0]:
        return True
    return len(a[2]&b[2])>=.55*max(1,len(a[2]|b[2]))

def select(rows, signals):
    # 先留足三类位置，再用符合门槛且不重复的增长商品补缺。
    chosen=[]
    domains=Counter()
    sellers=Counter()
    def add(row,bucket):
        if len(chosen)>=LIMIT or row.get('bucket'):
            return False
        key=row['_identity']
        seller=row['_seller']
        if (seller and sellers[seller]>=2) or any(similar(key,r['_identity']) for r in chosen):
            return False
        domain=key[1]
        if domain and domains[domain]>=3:
            return False
        row['bucket']=bucket
        chosen.append(row)
        domains[domain]+=1
        sellers[seller]+=1
        return True
    def score(row):
        title,domain,_=row['_identity']
        boost=signals.get(domain,0) if domain else 0
        return -(row['trend']['score']+min(8,max(-8,boost))),-(row['trend']['wants'] or 0),-row['trend']['end'],row['item_id']
    ordered=sorted(rows,key=score)
    for bucket,limit in [('高增长',5),('潜力新品',3),('探索推荐',2),('高增长',LIMIT)]:
        n=0
        for row in ordered:
            if n>=limit or len(chosen)>=LIMIT:
                break
            if bucket=='高增长' and row['trend'].get('early'):
                continue
            if bucket=='潜力新品' and not row['_recent']:
                continue
            if bucket=='探索推荐':
                if not row['_novel'] or (row['_identity'][1] and domains[row['_identity'][1]]):
                    continue
            if add(row,bucket):
                n+=1
    return [{k:v for k,v in r.items() if not k.startswith('_')} for r in chosen]

def early(samples,now):
    if not samples or not 0<=now-samples[-1]['at']<=FRESH:
        return None
    latest=samples[-1]
    total=latest['want_count']
    if total is None or total<=0:
        return None
    earlier=[s for s in samples[:-1] if s['want_count'] is not None]
    start=earlier[0] if earlier else None
    span=latest['at']-start['at'] if start else 0
    if start and (not 3600<=span<DAY-TOLERANCE or total<=start['want_count']):
        return None
    if not start and total<10:
        return None
    def change(metric):
        if start and latest[metric] is not None and start[metric] is not None:
            return latest[metric]-start[metric]
    # 单次读数只比较累计量，不推算日增量，也不占用日增长位置。
    return dict(early=True,wants=change('want_count'),collections=change('collect_count'),
                views=change('browse_count'),streak=0,total=total,acceleration=None,intent=None,
                score=min(30,total/5)+min(30,change('want_count') or 0),
                start=start['at'] if start else None,end=latest['at'])

def recommend(conn, uid, opts, now, published, outcomes=()):
    series = defaultdict(list)
    for row in conn.execute("""SELECT * FROM heat_samples WHERE uid=? AND at BETWEEN ? AND ?
        AND source!='card' ORDER BY at""",(uid,now-(MAX_DAYS+1)*DAY,now)):
        series[row['item']].append(row)
    counts = dict(pool=0,published=0,excluded=0,insufficient=0,flat=0,qualified=0)
    items=[]
    familiar=[]
    signals=Counter()
    by_item=Counter()
    for trial in outcomes:
        if trial['paid'] and trial['gross']>trial['refunds']:
            by_item[trial['item']]+=5
        elif trial['mature'] and not trial['uncertain'] and not trial['paid']:
            by_item[trial['item']]-=2
    midnight=(now+28800)//DAY*DAY-28800
    discovered=ignored=0
    for row in conn.execute("""SELECT p.item,p.body,p.collected_at,p.imported,coalesce(e.available,1) AS available,
            i.at ignored, o.source origin
        FROM products p LEFT JOIN heat_entities e USING(uid,item)
        LEFT JOIN sample_visible_history h USING(uid,item) LEFT JOIN selection_ignored i USING(uid,item)
        LEFT JOIN selection_origins o USING(uid,item)
        WHERE p.uid=? AND (p.imported=1 OR h.item IS NOT NULL)""",(uid,)):
        counts['pool']+=1
        key=row['item']
        product=json.loads(row['body'])
        evidence=eligible_evidence(product,opts)
        eligible=bool(row['available'] and evidence)
        if eligible and not row['imported'] and midnight<=(row['collected_at'] or 0)<=now:
            discovered+=1
        ident=identity(product.get('title',''))
        if key in published or row['imported'] or row['ignored']:
            familiar.append(ident)
            if ident[1]:
                signals[ident[1]]+=(-3 if row['ignored'] else int(key in published)+by_item[key])
        if key in published:
            counts['published']+=1
            continue
        if not eligible or row['ignored']:
            ignored+=int(bool(row['ignored']))
            counts['excluded']+=1
            continue
        recent=not row['imported'] and 0<=(now-(row['collected_at'] or 0))<=3*DAY
        trend=features(series[key],now)
        if not trend and recent:
            trend=early(series[key],now)
        if not trend:
            counts['insufficient']+=1
            continue
        if trend['wants'] is not None and trend['wants']<=0:
            counts['flat']+=1
            continue
        counts['qualified']+=1
        display={k:product.get(k) for k in ('title','price','category','seller','seller_url','url')}
        display.update({metric:series[key][-1][metric] for metric in HEAT_METRICS})
        items.append(dict(display,item_id=key,images=(product.get('images') or [])[:1],
                          file_evidence=evidence,collected_at=row['collected_at'],trend=trend,
                          origin=row['origin'] or ('分享导入' if row['imported'] else '既有采集'),
                          _identity=ident,_recent=recent,_seller=product.get('seller_id')))
    rank([r for r in items if not r['trend'].get('early')],None)
    for row in items:
        ident=row['_identity']
        row['_novel']=not any((ident[1] and ident[1]==known[1]) or similar(ident,known) for known in familiar)
    return dict(items=select(items,signals),counts=counts,minimum=opts['minimum'],maximum=opts['maximum'],
                discovered=discovered,ignored=ignored)
