import {useEffect,useState,type ReactNode} from 'react';
import {ExternalLink} from 'lucide-react';

/** 历史指标来自归档，采集时间固定为首次入库，图片和卖家信息由缓存补齐。 */
type Item={
 /** 闲鱼商品 ID，用于观察和发布关联。 */
 item_id:string;
 /** 最近归档的商品标题。 */
 title:string;
 /** 归档时的人民币价格。 */
 price?:string;
 /** 最近实际采集的 Unix 秒。 */
 at:number;
 /** 首次入库的 Unix 秒，无法追溯的旧记录为空。 */
 collected_at?:number|null;
 /** 形成该条归档的采集来源。 */
 source:string;
 /** 卖家明确说明的网盘交付线索。 */
 file_evidence:string;
 /** 已保存的商品图片，旧记录可能缺失。 */
 images?:string[];
 /** 已保存的卖家展示名称。 */
 seller?:string;
 /** 已保存的卖家主页链接。 */
 seller_url?:string;
 /** 已保存的商品链接，缺失时按商品 ID 构造。 */
 url?:string;
 /** 闲鱼实际商品类目。 */
 category?:string;
 /** 采集时的想要人数，缺失时保留空值。 */
 want_count?:number|null;
 /** 采集时的收藏人数，缺失时保留空值。 */
 collect_count?:number|null;
 /** 采集时的浏览次数，缺失时保留空值。 */
 browse_count?:number|null;
};
/** 服务端按去重商品分页返回历史快照与总记录数。 */
type History={
 /** 当前页的归档记录。 */
 items:Item[];
 /** 服务端校正后的页码。 */
 page:number;
 /** 当前历史记录的总页数。 */
 pages:number;
 /** 全部去重历史商品数量。 */
 total:number;
};
/** 历史分页读取与行内观察、发布操作由选品页面拥有。 */
type Props={
 /** 采集或复查任务变化时使已加载历史失效。 */
 refreshKey:string;
 /** 读取当前用户已保存的指定页，结果无需访问闲鱼。 */
 read:(action:string,input:Record<string,unknown>)=>Promise<unknown>;
 /** 按商品 ID 渲染当前目标账号的观察与发布操作。 */
 renderAction?:(item:string,rank:number)=>ReactNode;
};
/** 历史记录沿用采集榜的想要、收藏、浏览展示顺序。 */
const labels={want_count:'想要',collect_count:'收藏',browse_count:'浏览'} as const;
/** 历史时间统一使用北京时间并精确到秒。 */
const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
/** 分页按钮与采集榜使用相同尺寸和颜色。 */
const button='rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 disabled:opacity-50';

/** 商品行沿用采集热度榜样式，翻页与刷新只读取已保存数据。 */
export default function SampleHistory({refreshKey,read,renderAction}:Props){
 /** 请求页码由用户翻页更新，最终展示以服务端校正结果为准。 */
 const [page,setPage]=useState(1);
 /** 当前请求持有的归档数据，换页时清空以免旧页冒充新页。 */
 const [data,setData]=useState<History>();
 /** 历史读取失败的页面提示。 */
 const [error,setError]=useState('');
 useEffect(/* 同步历史页，清理时丢弃旧页请求的迟到响应。 */()=>{
  /** 仅当前 effect 对应的请求有权写入组件状态。 */
  let active=true;
  setError('');
  setData(undefined);
  read('sample_history',{page}).then(/* 只接收当前页的有效归档响应。 */result=>{if(active)setData(result as History)})
   .catch(/* 失效请求的失败也不得覆盖新页状态。 */()=>{if(active)setError('暂时无法读取历史商品')});
  return /* 换页、刷新或卸载后撤销旧请求的写入权。 */()=>{active=false};
 },[page,refreshKey,read]);
 if(error)return <p role="alert">{error}</p>;
 if(!data)return <p className="mt-4 text-sm">正在读取历史商品…</p>;
 if(!data.items.length)return <p className="mt-4 text-sm text-slate-600">暂无历史采集商品。</p>;
 return <div>
  <ul className="mt-3 divide-y">{/* 每行只使用归档及已有的展示信息。 */}{data.items.map(/* 商品与页内下标决定操作绑定和连续序号。 */(item,index)=><li key={item.item_id} className="flex flex-wrap items-center gap-3 py-3">
   <span className="min-w-5 text-sm font-semibold tabular-nums" aria-label={'第 '+((data.page-1)*10+index+1)+' 条'}>{(data.page-1)*10+index+1}</span>
   {item.images?.[0]&&<img src={item.images[0]} loading="lazy" referrerPolicy="no-referrer" className="h-14 w-14 rounded object-cover" alt=""/>}
   <div className="min-w-40 flex-1">
    <a className="font-medium" href={item.url||'https://www.goofish.com/item?id='+encodeURIComponent(item.item_id)} target="_blank" rel="noreferrer">{item.title} <ExternalLink className="inline" size={13}/></a>
    <p className="mt-1 text-sm text-slate-600">¥{item.price}　{item.seller_url?<a href={item.seller_url} target="_blank" rel="noreferrer">{item.seller||item.seller_url}</a>:item.seller}</p>
    <p className="mt-1 flex flex-wrap gap-x-4 text-sm tabular-nums text-slate-700">
     {/* 数字分组与采集热度榜一致，未采到的指标保留为空。 */}
     {(Object.keys(labels) as (keyof typeof labels)[]).map(/* 当前指标依次对应想要、收藏和浏览。 */metric=><span key={metric}>{labels[metric]} {item[metric]==null?'—':item[metric].toLocaleString('zh-CN')}</span>)}
    </p>
    {item.file_evidence&&<p className="mt-1 text-xs text-slate-500">{item.category&&'闲鱼商品分类 · '+item.category+'　'}卖家描述含「{item.file_evidence}」</p>}
    <p className="mt-1 text-xs text-slate-500">{item.source&&item.source+' · '}采集时间 <strong className="text-slate-800">{item.collected_at?clock.format(item.collected_at*1000):'—'}</strong></p>
   </div>
   {renderAction?.(item.item_id,(data.page-1)*10+index+1)}
  </li>)}</ul>
  <nav aria-label="历史商品分页" className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4 text-sm text-slate-600">
   <span>共 {data.total} 件 · 每页 10 件</span>
   <div className="flex items-center gap-3">
    <button type="button" className={button} disabled={data.page<=1} onClick={/* 当前响应页决定上一页的请求页码。 */()=>setPage(data.page-1)}>上一页</button>
    <span aria-live="polite" className="tabular-nums">第 {data.page} / {data.pages} 页</span>
    <button type="button" className={button} disabled={data.page>=data.pages} onClick={/* 当前响应页决定下一页的请求页码。 */()=>setPage(data.page+1)}>下一页</button>
   </div>
  </nav>
 </div>;
}
