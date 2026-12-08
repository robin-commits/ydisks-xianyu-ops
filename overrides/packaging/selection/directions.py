"""从已采集的商品标题和精确想要增量归纳可交付的具体资料。"""
import re
import unicodedata

from discovery import title_terms
from market import file_evidence, money

# 同一种文件的常见异写。其余用途从真实标题抽取，避免用预设类目代替需求。
ALIASES = (
    (r'幼儿园.{0,5}毕业.{0,4}(?:纪念册|相册|手册)', '幼儿园毕业纪念册模板'),
    (r'(?:拼豆|拼拼豆).{0,4}(?:图纸|图案|图谱)', '拼豆图纸'),
)
SKIP = re.compile(r'代设计|代制作|代安装|远程安装|账号会员|会员账号|帐号会员|(?:会员|账号|帐号)(?:年卡|月卡|出租|租用|共享)|(?:售卖|出售)(?:账号|帐号)')
GENERIC = re.compile(r'^(?:电子|数字|网盘|下载|学习|设计|高清|通用|全套|批量|各种|全网|资源|资料|文件|素材|模板|软件|教程|合集|图纸|工作流|电子书|安装包|插件包|压缩包|源文件|PDF|PPTX?|PSD|PNG|JPEG|ZIP|EPUB|STL|AI)+$', re.I)


def purpose(title):
    text = unicodedata.normalize('NFKC', title)
    for pattern, label in ALIASES:
        if re.search(pattern, text):
            return label
    for term in title_terms(text):
        term = re.sub(r'^(?:适用|现货|精选|推荐|热卖|原创|自制|分享|下载)+', '', term).strip()
        term = re.sub(r'(模板|图纸|打卡表|记录表|手册|纪念册|清单|课件|预设|练习册|图解|电子书|工作流)\s*(?:pdf|pptx?|psd|xlsx?|epub|png|json)$',r'\1',term,flags=re.I)
        if len(term) >= 4 and not GENERIC.fullmatch(term.replace(' ', '')):
            return term.casefold()
    return None


def board(rows, lower, upper):
    groups = {}
    missing = 0
    for entity, change in rows:
        if not entity['available'] or entity['price'] is None:
            continue
        try:
            price = money(entity['price'])
        except ValueError:
            continue
        if (lower and price < money(lower)) or (upper and price > money(upper)):
            continue
        title = entity['title']
        if SKIP.search(title) or not file_evidence(dict(title=title,description=entity['evidence'] or '')):
            continue
        label = purpose(title)
        if not label:
            continue
        if 'want_count' not in change:
            missing += 1
            continue
        delta = change['want_count']['delta']
        g = groups.setdefault(label, dict(name=label, delta=0, sellers=set(), items=[]))
        g['delta'] += delta
        if delta > 0 and entity['seller_id']:
            g['sellers'].add(entity['seller_id'])
        g['items'].append(dict(item=entity['item'],title=title,price=str(price),delta=delta,
                               ready=bool(entity['stored']),seller=entity['seller']))
    ranked, leads = [], []
    for group in groups.values():
        group['sellers'] = len(group['sellers'])
        group['samples'] = len(group['items'])
        if group['sellers'] < 1 or group['delta'] <= 0:
            continue
        group['items'].sort(key=lambda r: (-r['delta'], r['item']))
        (ranked if group['sellers'] >= 2 else leads).append(group)
    for collection in (ranked, leads):
        collection.sort(key=lambda r: (-r['sellers'], -r['delta'], r['name']))
    return dict(ranked=ranked, leads=leads, missing=missing, minimum=lower, maximum=upper)
