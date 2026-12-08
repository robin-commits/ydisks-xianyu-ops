import {useEffect,useState} from 'react';

type Sample={item:string;title:string;seller?:string;price:string;delta:number;ready:boolean};
type Direction={name:string;sellers:number;samples:number;delta:number;items:Sample[]};
export type MaterialDirections={ranked:Direction[];leads:Direction[];missing:number;minimum:string;maximum:string};
const button='rounded-lg border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-50';

export function MaterialBoard({data,renderAction}:{data:MaterialDirections;renderAction:(item:string)=>React.ReactNode}){
 function group(g:Direction,ranked:boolean){
  return <details key={g.name} className="rounded-lg border p-3">
   <summary className="cursor-pointer"><strong>{g.name}</strong>　<span className="text-sm text-slate-600">{g.sellers} 位卖家上涨 · {g.samples} 件有效样本 · 想要净增 {g.delta}</span></summary>
   <ul className="mt-2 divide-y">{g.items.map(r=><li key={r.item} className="flex flex-wrap items-center justify-between gap-2 py-2">
    <div><a className="text-sm underline" target="_blank" rel="noreferrer" href={'https://www.goofish.com/item?id='+encodeURIComponent(r.item)}>{r.title}</a>
     <p className="text-xs text-slate-600">{r.seller}　¥{r.price}　想要净增 {r.delta>0?'+':''}{r.delta}</p></div>
    {ranked&&r.delta>0&&(r.ready?renderAction(r.item):<span className="text-xs text-slate-500">可在分享导入核验详情</span>)}
   </li>)}</ul>
  </details>;
 }
 return <div className="mt-4 space-y-3">
  <p className="text-sm text-slate-600">近 3 天 · {data.minimum||'0'} 元起{data.maximum?'，最高 '+data.maximum+' 元':''} · 至少 2 位不同卖家想要上涨 · 按同用途资料归组</p>
  {data.ranked.length?data.ranked.map(g=>group(g,true)):<p className="rounded-lg bg-slate-50 p-4">尚无达到两位卖家上涨门槛的资料方向。</p>}
  {data.leads.length>0&&<details><summary className="cursor-pointer text-sm">单卖家观察线索（{data.leads.length}）</summary><div className="mt-2 space-y-2">{data.leads.map(g=>group(g,false))}</div></details>}
  {data.missing>0&&<p className="text-xs text-slate-500">{data.missing} 件匹配资料缺少可比的 3 天快照。</p>}
 </div>;
}

type Trial={batch:string;source:'rising'|'wanted';item:string;title:string;price:string;account:string;started:number;mature:boolean;paid:number;gross:number;refunds:number;cost:number|null;net:number|null;uncertain:number};
const sourceName={rising:'多卖家升温',wanted:'累计想要优先'};
const yuan=(cents:number)=>'¥'+(cents/100).toFixed(2);
type Call=(action:string,data?:Record<string,unknown>)=>Promise<unknown>;

export function TrialReport({call,target}:{call:Call;target:string}){
 const [rows,setRows]=useState<Trial[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(true);
 const [revision,refresh]=useState(0),[band,setBand]=useState('all'),[saving,setSaving]=useState('');
 useEffect(()=>{let active=true;setLoading(true);setError('');
  call('trial_report').then(v=>{if(active)setRows((v as {rows:Trial[]}).rows)})
   .catch(e=>{if(active)setError(String(e))}).finally(()=>{if(active)setLoading(false)});
  return ()=>{active=false};
 },[call,revision]);
 const owned=rows.filter(r=>r.account===target);
 const prices=Array.from(new Set(owned.map(r=>Number(r.price)))).sort((a,b)=>a-b);
 const shown=owned.filter(r=>band==='all'||Number(r.price)===Number(band));
 return <div className="mt-4 space-y-3">
  <div className="flex flex-wrap items-center gap-3"><label className="text-sm">发布价　<select value={band} onChange={e=>setBand(e.target.value)}><option value="all">全部</option>{prices.map(p=><option key={p} value={p}>¥{p}</option>)}</select></label>
   <button className={button} disabled={loading} onClick={()=>refresh(n=>n+1)}>刷新试卖统计</button></div>
  {error&&<p role="alert" className="text-red-700">{error}</p>}
  {loading?<p>正在读取试卖记录…</p>:!error&&<>
   <div className="grid gap-2 sm:grid-cols-2">{(['rising','wanted'] as const).map(key=>{
    const complete=shown.filter(r=>r.source===key&&r.mature);
    const clean=complete.filter(r=>r.net!==null);
    return <div key={key} className="rounded-lg border p-3"><strong>{sourceName[key]}</strong>
    <p className="text-sm">满 7 天 {complete.length} 件 · 每件已记录付款 {complete.length?(complete.reduce((a,r)=>a+r.paid,0)/complete.length).toFixed(1):'—'} 单</p>
    <p className="text-sm">每件净收益 {clean.length===complete.length&&clean.length?yuan(clean.reduce((a,r)=>a+r.net!,0)/clean.length):'—'}</p></div>;
   })}</div>
   <p className="text-xs text-slate-600">按成功发布后的前 7 天付款记录统计。扣除这些订单的已确认退款和每件商品一次性资源成本。成本未填或金额、付款时间待核对时，净收益暂缺。旧发布不补猜来源。</p>
   {!shown.length&&<p className="py-3 text-sm">当前账号和价格下暂无试卖商品。从升温榜或按想要排序的热度榜成功发布后会出现在这里。</p>}
   {shown.map(r=><div className="rounded-lg border p-3 text-sm" key={r.batch}><a className="font-medium underline" href={'https://www.goofish.com/item?id='+r.item} target="_blank" rel="noreferrer">{r.title}</a>
    <p>{sourceName[r.source]} · 发布价 ¥{r.price} · {r.mature?'已满 7 天':'观察中'} · 已记录付款 {r.paid} 单 · 退款 {yuan(r.refunds)} · 净收益 {r.net===null?'—':yuan(r.net)}{r.uncertain>0?' · 待核对 '+r.uncertain+' 单':''}</p>
    <form key={r.cost??'unset'} className="mt-2 flex items-center gap-2" onSubmit={async e=>{e.preventDefault();const cost=new FormData(e.currentTarget).get('cost');setSaving(r.batch);setError('');
     try{await call('trial_cost',{batch:r.batch,cost});refresh(n=>n+1)}catch(ex){setError(String(ex))}finally{setSaving('')}}}>
     <label>资源成本（元） <input name="cost" type="number" min="0" step="0.01" defaultValue={r.cost===null?'':r.cost/100} placeholder="待填写" className="w-24 rounded border p-1"/></label>
     <button className={button} disabled={!!saving}>保存成本</button></form></div>)}</>}
 </div>;
}
