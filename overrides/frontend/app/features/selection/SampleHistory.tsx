import {useEffect,useState,type ReactNode} from 'react';

type Item={item_id:string;title:string;price?:string;at:number;source:string;file_evidence:string;want_count?:number|null;collect_count?:number|null;browse_count?:number|null};
type History={items:Item[];page:number;pages:number;total:number};
const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
const button='rounded-lg border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-50';

// 商品按 ID 合并，读取已保存的最新数据，翻页时显示对应页的采集时间。
export default function SampleHistory({refreshKey,read,renderAction}:{refreshKey:string;read:(action:string,input:Record<string,unknown>)=>Promise<unknown>;renderAction?:(item:string)=>ReactNode}){
 const [page,setPage]=useState(1),[data,setData]=useState<History>(),[error,setError]=useState('');
 useEffect(()=>{
  let active=true;
  setError('');
  setData(undefined);
  read('sample_history',{page}).then(result=>{if(active)setData(result as History)})
   .catch(()=>{if(active)setError('暂时无法读取历史商品')});
  return ()=>{active=false};
 },[page,refreshKey,read]);
 if(error)return <p role="alert">{error}</p>;
 if(!data)return <p className="mt-4 text-sm">正在读取历史商品…</p>;
 if(!data.items.length)return <p className="mt-4 text-sm text-slate-600">暂无历史采集商品。</p>;
 return <div className="mt-4">
  <ul className="divide-y">{data.items.map(item=><li key={item.item_id} className="flex flex-wrap items-center gap-3 py-3 text-sm">
   <div className="min-w-40 flex-1">
    <a className="font-medium" href={'https://www.goofish.com/item?id='+item.item_id} target="_blank" rel="noreferrer">{item.title}</a>
    <p className="mt-1 text-slate-600">¥{item.price} · 想要 {item.want_count??'—'} · 收藏 {item.collect_count??'—'} · 浏览 {item.browse_count??'—'}</p>
    <p className="mt-1 text-xs text-slate-500">{item.source} · {item.file_evidence}</p>
    <p className="mt-1 text-xs text-slate-500">最近采集 <strong className="text-slate-800">{clock.format(item.at*1000)}</strong></p>
   </div>
   {renderAction?.(item.item_id)}
  </li>)}</ul>
  {data.pages>1&&<nav aria-label="历史商品分页" className="mt-3 flex items-center gap-3 text-sm">
   <span>共 {data.total} 件</span>
   <button className={button} disabled={data.page<=1} onClick={()=>setPage(data.page-1)}>上一页</button>{data.page} / {data.pages}
   <button className={button} disabled={data.page>=data.pages} onClick={()=>setPage(data.page+1)}>下一页</button>
  </nav>}
 </div>;
}
