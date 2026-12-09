import {useState} from 'react';
import type {MaterialDirections} from './MaterialBoard';
import {ExternalLink} from 'lucide-react';

const labels = {want_count:'想要', collect_count:'收藏', browse_count:'浏览'} as const;
type Metric = keyof typeof labels;
type Change = {delta:number;from:number;to:number};
type Row = {item:string;title:string;seller?:string;category?:string;at:number|null;samples:number;available:boolean;
 counts:Partial<Record<Metric,number|null>>;change:Partial<Record<Metric,Change>>;rising_sellers:number};
export type HeatHistory = {enabled:boolean;watched:string[];rising_windows?:Record<string,Row[]>;metric?:Metric;windows:Record<string,Row[]>;
 directions?:MaterialDirections;review?:{state:string;message:string;created:number}};
type Props = {history:HeatHistory;busy:boolean;onWatch:(item:string,selected:boolean)=>void;
 onEnable:(enabled:boolean)=>void;onReview:()=>void};
const control='rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 disabled:opacity-50';
const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});

// 比较区间以两次实际采集时间展示，缺失值与观测到的零分别显示。
export default function HeatTrends({history,busy,onWatch,onEnable,onReview}:Props){
 const [days,setDays]=useState('1');
 const [onlyWatched,setOnlyWatched]=useState(false);
 const allRows=history.windows[days]??[];
 const focus=allRows.filter(r=>history.watched.includes(r.item));
 const rows=onlyWatched?focus:(history.rising_windows?.[days]??allRows);
 const review=history.review;
 const running=review&&['queued','running'].includes(review.state);
 return <div className="mt-4 space-y-4 border-t border-slate-200 pt-4">
  <div className="flex flex-wrap items-center justify-between gap-3">
   <div className="flex flex-wrap gap-2" aria-label="增量对比时间">
    {Object.entries({'1':'近 24 小时','3':'近 3 天','7':'近 7 天'}).map(([k,label])=><button key={k} type="button" aria-pressed={days===k}
     className={control+(days===k?' border-slate-700 font-semibold':'')} onClick={()=>setDays(k)}>{label}</button>)}
   </div>
   <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyWatched} onChange={e=>setOnlyWatched(e.target.checked)}/>重点复查（{history.watched.length}/10）</label>
  </div>
  <div className="flex flex-wrap items-center gap-3 text-sm text-slate-600">
   <span>重点定时复查 · {history.enabled?'每天 09:00、21:00（北京时间）':'已暂停'}</span>
   <button type="button" className={control} disabled={busy} onClick={()=>onEnable(!history.enabled)}>{history.enabled?'暂停复查':'开启定时复查'}</button>
   <button type="button" className={control} disabled={busy||!!running||history.watched.length===0} onClick={onReview}>{running?'复查进行中…':'复查一次'}</button>
  </div>
  {review&&<p className="text-xs text-slate-600" role="status">最近复查　<strong>{clock.format(review.created*1000)}</strong>　{running?'已入队或正在核验':review.message}</p>}
  {!rows.length?<p className="py-5 text-sm text-slate-500">{onlyWatched?'观察列表为空，可在热度榜添加商品。':'当前范围内暂无'+labels[history.metric??'want_count']+'净增为正的可比商品。'}</p>:
   <ul className="divide-y divide-slate-200">{rows.map(r=>{
    const watched=history.watched.includes(r.item);
    const metrics=Object.keys(labels) as Metric[];
    const hasChanges=metrics.some(k=>r.change[k]);
    return <li key={r.item} className="py-3">
     <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 flex-1"><a href={'https://www.goofish.com/item?id='+encodeURIComponent(r.item)} target="_blank" rel="noreferrer" className="font-medium text-slate-900 hover:underline">{r.title} <ExternalLink className="inline" size={13}/></a>
       <p className="mt-0.5 text-xs text-slate-500">{[r.seller,r.category].filter(Boolean).join(' · ')}
        {r.rising_sellers>1&&' · 本类目有 '+r.rising_sellers+' 位卖家的商品想要增长'}</p></div>
      <button type="button" className={control} disabled={busy} onClick={()=>{if(!watched&&history.watched.length>=10)setOnlyWatched(true);else onWatch(r.item,!watched)}}>{watched?'移出观察':history.watched.length>=10?'管理观察':'加入观察'}</button>
     </div>
     <div className="mt-2 grid grid-cols-3 gap-2 text-sm tabular-nums">{metrics.map(k=>{
      const c=r.change[k],v=r.counts[k];
      return <div key={k}><span className="text-slate-600">{labels[k]}净增 </span>
       <strong className={c&&c.delta>0?'text-emerald-700':'text-slate-800'}>{c?(c.delta>0?'+':'')+c.delta.toLocaleString('zh-CN'):'—'}</strong>
       <div className="text-xs text-slate-500">{v==null?'未采到':'累计 '+v.toLocaleString('zh-CN')}</div></div>
     })}</div>
     <div className="mt-2 text-xs text-slate-600">
      {!r.available?'商品当前不符合在售虚拟资源条件':!hasChanges?(r.samples===1?'首次记录':r.samples===0?'等待采样':'当前窗口缺少可比样本'):null}
      {r.at&&<>　最近采集 <strong>{clock.format(r.at*1000)}</strong></>}
      {hasChanges&&<details className="mt-1"><summary className="cursor-pointer">查看实际对比时间</summary>
       {metrics.map(k=>{const c=r.change[k];return c&&<div key={k}>{labels[k]}　{clock.format(c.from*1000)} 至 {clock.format(c.to*1000)}</div>})}
      </details>}</div>
    </li>
   })}</ul>}
 </div>
}
