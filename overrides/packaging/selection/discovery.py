"""从已知商品标题提取资料用途，仅用于本地热度历史分组。"""
import re
import unicodedata

# 优先使用标题中明确命名的文件、模板、曲谱、图纸等，避免整段卖家文案进入下次查询。
SUFFIX = re.compile(r'([一-鿿A-Za-z0-9]{2,12}(?:\s*(?:PPTX?|PDF|PSD|SVG|WAV|PNG|XLSX?|EPUB|MOBI|STL|JSON|GGUF)(?![a-z0-9])|工作流|电子书|安装包|插件包|提示词|模型文件|源文件|素材库|图纸|纸样|图解|模板|课件|存档|吉他谱|钢琴谱|曲谱|简谱|食谱|配方|预设|音效|素材包|记录表|打卡表|清单|练习册|攻略))', re.I)
AD_COPY = re.compile(r'自动发货|自动秒发|虚拟商品|电子版|电子文件|高清无水印|可打印|可编辑|全套|精选|最新|独家|原创|高清|合集|秒发|整套|\d+(?:万|套|款|张|份|页|G|GB)',re.I)
GENERIC = {'电子','可改','下载','文件','资料','通用','网盘','链接','分享','打包','不限','批发'}


def title_terms(title):
    cleaned = AD_COPY.sub(' ', unicodedata.normalize('NFKC',title[:160]))
    terms = []
    for match in SUFFIX.finditer(cleaned):
        term = ' '.join(match[1].split())
        if not any(term.startswith(word) for word in GENERIC) and not re.search(r'\d{5}',term):
            terms.append(term)
    return terms[:3]
