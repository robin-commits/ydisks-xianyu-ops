import {useEffect, useState} from 'react';

type Card={item_id:string;title:string;price?:string;new?:boolean;want_count?:number|null;collect_count?:number|null;browse_count?:number|null};
type Run={id:number;created:number;scheduled:boolean;state:string;message:string;cards:Card[]|null;details:Card[]|null};
type History={runs:Run[];page:number;pages:number;total:number};
const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
const states:Record<string,string>={queued:'排队中',running:'采集中',done:'已完成',partial:'部分完成',blocked:'读取中断',failed:'失败'};
const button='rounded-lg border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-50';

export default function SampleHistory({refreshKey,read}:{refreshKey:string;read:(action:string,input:Record<string,unknown>)=>Promise<unknown>}){
 const [page,setPage]=useState(1),[data,setData]=useState<History>(),[error,setError]=useState('');
 useEffect(()=>{
  let active=true;
  setError('');
  read('sample_history',{page}).then(result=>{if(active)setData(result as History)})
   .catch(()=>{if(active)setError('暂时无法读取采集批次')});
  return ()=>{active=false};
 },[page,refreshKey,read]);
 if(error)return <p role="alert">{error}</p>;
 if(!data)return <p className="mt-4 text-sm">正在读取采集批次…</p>;
 if(!data.runs.length)return <p className="mt-4 text-sm text-slate-600">暂无采集批次。</p>;
 return <div className="mt-4 space-y-2">
  {data.runs.map(run=><details key={run.id} className="rounded-lg border border-slate-200 p-3 text-sm">
   <summary className="cursor-pointer"><strong>{clock.format(run.created*1000)}</strong> · {run.scheduled?'定时':'手动'} · {states[run.state]??run.state}
    {run.cards&&' · 首页 '+run.cards.length+' 件 · 首次发现 '+run.cards.filter(card=>card.new).length+' 件'}
    {run.details&&' · 读取详情 '+run.details.length+' 件'}</summary>
   {run.message&&<p className="mt-2 text-slate-600">{run.message}</p>}
   {run.cards===null&&<p className="mt-2 text-slate-500">此批次暂无逐件记录。</p>}
   {Boolean(run.cards?.length)&&<div className="mt-2"><h3 className="font-medium">首页商品</h3><ul className="divide-y">{run.cards!.map(c=><li key={c.item_id} className="py-1">
    {c.new&&<span className="mr-2 text-emerald-700">新增</span>}<a href={'https://www.goofish.com/item?id='+c.item_id} target="_blank" rel="noreferrer">{c.title||c.item_id}</a>
   </li>)}</ul></div>}
   {Boolean(run.details?.length)&&<div className="mt-2"><h3 className="font-medium">本批详情读数</h3><ul className="divide-y">{run.details!.map(c=><li key={c.item_id} className="py-1">
    <a href={'https://www.goofish.com/item?id='+c.item_id} target="_blank" rel="noreferrer">{c.title||c.item_id}</a>
    <span className="ml-2 text-slate-500">想要 {c.want_count??'—'} · 收藏 {c.collect_count??'—'} · 浏览 {c.browse_count??'—'}</span>
   </li>)}</ul></div>}
  </details>)}
  {data.pages>1&&<nav aria-label="采集批次分页" className="flex items-center gap-3 text-sm">
   <button className={button} disabled={page<=1} onClick={()=>setPage(page-1)}>上一页</button>{data.page} / {data.pages}
   <button className={button} disabled={page>=data.pages} onClick={()=>setPage(page+1)}>下一页</button>
  </nav>}
 </div>;
}
