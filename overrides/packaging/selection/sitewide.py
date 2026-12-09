"""把经部署者核实来源和范围的完整闲鱼在售商品快照制成可查询的网盘发货榜。"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from market import HEAT_METRICS, ITEM, cloud_delivery_evidence, money, product, strategy

CATALOG = Path('selection/catalog/sitewide-ranking.sqlite')
LIMIT = 10
MAX_LINE = 65536
NO_SOURCE = '尚未接入可验证的闲鱼全站网盘发货商品榜'


def cents(value):
    scaled = money(value) * 100
    if scaled != scaled.to_integral_value():
        raise ValueError('快照价格必须精确到分')
    return int(scaled)


def normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError('商品记录需要是 JSON 对象')
    key = raw.get('item_id')
    if not isinstance(key, str) or not ITEM.fullmatch(key):
        raise ValueError('无效商品 ID')
    if raw.get('status') not in ('在线','在售'):
        raise ValueError('快照必须只包含在售商品')
    if raw.get('price_kind') not in ('fixed','range','negotiable','free'):
        raise ValueError('缺少可识别的标价类型')
    for k in ('title','description'):
        if not isinstance(raw.get(k),str) or (k=='title' and not raw[k].strip()):
            raise ValueError('缺少判断交付方式所需的标题或描述')
    if raw['price_kind'] != 'fixed' or not cloud_delivery_evidence(raw):
        return key,None
    if any(raw.get(m) is not None and
           (type(raw[m]) is not int or not 0 <= raw[m] <= 2**53-1) for m in HEAT_METRICS):
        raise ValueError('热度指标须为精确非负整数或 null')
    if not isinstance(raw.get('image_urls',[]),list) or any(not isinstance(u,str) for u in raw.get('image_urls',[])):
        raise ValueError('商品图片字段无效')
    detail=product(raw,key)
    detail['file_evidence']=cloud_delivery_evidence(detail)
    return key,(key,cents(detail['price']),*(detail[m] for m in HEAT_METRICS),json.dumps(detail,ensure_ascii=False))


def build(stream, output, *, source_url, as_of, expected, sha256):
    """流式构建独立 SQLite 文件。校验成功后原子替换；错误或较旧快照不能覆盖在线数据。"""
    import fcntl
    url=urlsplit(source_url)
    if url.scheme!='https' or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('来源说明需要不含凭据的 HTTPS 文档地址')
    if not re.fullmatch(r'[0-9a-f]{64}',sha256) or type(expected) is not int or expected<1:
        raise ValueError('需要来源方提供的 SHA-256 和全量商品数')
    if type(as_of) is not int or not 0<as_of<=time.time():
        raise ValueError('必须提供有效的快照时间（Unix 秒）')
    output=Path(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        temp=Path(work)/'new.sqlite'
        digest=hashlib.sha256()
        total=0
        with closing(sqlite3.connect(temp)) as db:
            db.executescript("""
              PRAGMA temp_store=FILE;
              CREATE TEMP TABLE seen(id TEXT PRIMARY KEY) WITHOUT ROWID;
              CREATE TABLE listings(id TEXT PRIMARY KEY,price INTEGER,want_count INTEGER,collect_count INTEGER,browse_count INTEGER,body TEXT) WITHOUT ROWID;
              CREATE INDEX listings_price ON listings(price);
              CREATE TABLE receipt(source_url TEXT,as_of INTEGER,total INTEGER,sha256 TEXT);
            """)
            while line:=stream.readline(MAX_LINE+1):
                if len(line)>MAX_LINE:
                    raise ValueError(f'第 {total+1} 行超出长度限制，未更新榜单')
                digest.update(line)
                total+=1
                if total>expected:
                    raise ValueError('商品数量超出来源声明')
                try:
                    key,row=normalize(json.loads(line))
                    db.execute('INSERT INTO seen VALUES(?)',(key,))
                    if row:
                        db.execute('INSERT INTO listings VALUES(?,?,?,?,?,?)',row)
                except (ValueError,TypeError,sqlite3.IntegrityError) as exc:
                    raise ValueError(f'第 {total} 行无效或商品 ID 重复') from exc
            if total!=expected or digest.hexdigest()!=sha256:
                raise ValueError('快照记录数或 SHA-256 与来源清单不一致')
            db.execute('INSERT INTO receipt VALUES(?,?,?,?)',(source_url,as_of,total,sha256))
            db.commit()
        with (output.parent/(output.name+'.lock')).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if output.exists():
                with closing(sqlite3.connect(output.resolve().as_uri()+'?mode=ro',uri=True)) as prior:
                    stamp,checksum=prior.execute('SELECT as_of,sha256 FROM receipt').fetchone()
                if as_of<=stamp:
                    if as_of==stamp and checksum==sha256:
                        return
                    raise ValueError('已有相同时间的不同快照或更新的快照')
            os.chmod(temp,0o644)
            os.replace(temp,output)


def view(options):
    """在同一版快照中按价格和热度取前十，缺少参与比较的计数时保留缺口。"""
    if not CATALOG.exists():
        return dict(available=False,reason=NO_SOURCE,items=[])
    opts=strategy(options)
    low=money(opts['minimum'] or '0')*100
    high=money(opts['maximum'] or '99999999')*100
    # 精确到分的商品落入任意精度的查询区间，只需向内取整。
    bounds=(int(low.to_integral_value(rounding='ROUND_CEILING')),int(high.to_integral_value(rounding='ROUND_FLOOR')))
    order=[opts['sort'],*(m for m in HEAT_METRICS if m!=opts['sort'])]
    with closing(sqlite3.connect(CATALOG.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        receipt=db.execute('SELECT source_url,as_of,total FROM receipt').fetchone()
        size,missing=db.execute("""SELECT count(*),count(*) FILTER (WHERE want_count IS NULL OR collect_count IS NULL OR browse_count IS NULL)
            FROM listings WHERE price BETWEEN ? AND ?""",bounds).fetchone()
        result=dict(available=True,source_url=receipt['source_url'],as_of=receipt['as_of'],total=receipt['total'],
                    eligible=size,missing=missing,items=[],reason='')
        if missing:
            result['reason']=f'价格范围内有 {missing} 件商品缺少排序指标，暂无法确定全站名次'
            return result
        clause=', '.join(m+' DESC' for m in order)
        rows=db.execute(f'SELECT body FROM listings WHERE price BETWEEN ? AND ? ORDER BY {clause},id LIMIT ?',(*bounds,LIMIT))
        result['items']=[json.loads(row[0]) for row in rows]
        if not size:
            result['reason']='本期全站快照中，没有符合此价格和网盘发货条件的商品'
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=argparse.FileType('rb'))
    parser.add_argument('--output',type=Path,default=CATALOG)
    parser.add_argument('--source-url',required=True)
    parser.add_argument('--as-of',required=True,type=int)
    parser.add_argument('--expected',required=True,type=int)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--scope',required=True,choices=['goofish-all-active'])
    args=parser.parse_args()
    try:
        with args.input as stream:
            build(stream,args.output,source_url=args.source_url,as_of=args.as_of,expected=args.expected,sha256=args.sha256)
    except (ValueError,OSError,sqlite3.Error) as exc:
        parser.exit(1,str(exc)+'\n')
    print('快照已校验并可供选品服务读取')
