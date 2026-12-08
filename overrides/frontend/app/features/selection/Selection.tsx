import {useCallback, useEffect, useRef, useState} from 'react';
import {MaterialBoard,TrialReport} from './MaterialBoard';
import HeatTrends, {type HeatHistory} from './HeatTrends';
import {Clock, ChevronDown, Compass, LoaderCircle, ExternalLink, Play, Search} from 'lucide-react';
import {contractClient,runContractRequest} from '../../../shared/api-contract/client';
import {getAccountDetails} from '../accounts/api';
import {getAccountOrder,sortAccounts} from '../accounts/accountOrder';
import {getItemPublishBatch,previewItemPublishBatch,retryFailedItemPublishBatch,startItemPublishBatch} from '../items/api';

import {batchStatusText,canRetryBatch,isBatchInProgress} from '../items/batchState';

const metricLabels={want_count:'想要',collect_count:'收藏',browse_count:'浏览'} as const;
type Metric=keyof typeof metricLabels;
// 每个词的来源由本轮采集记录确定，前三个数各取自一位卖家。
type DiscoveryTerm={term:string;source:'scene'|'history'|'title'|'category'|'custom';sellers?:number;top_wants?:number[]};
const discoverySource={category:'闲鱼商品类目',scene:'场景探索',history:'历史复查',title:'商品标题',custom:'手动输入'};
// 部分榜单只包含访问中断前已核验的候选。
type Snapshot={query_plan?:DiscoveryTerm[];partial?:boolean;source:'cloud'|'archive'; account?:string; query:string; sort:Metric; captured:number; minimum:string; maximum:string};
type Options={category:string;topics:string[];keyword:string;minimum:string;maximum:string;sort:Metric;weekdays:number[];at:string};
type Product={item_id:string;title:string;description:string;price:string;images:string[];seller:string;seller_url:string;url:string;status:string;category?:string;file_evidence?:string;detail_checked_at?:number;detail_reused?:boolean} & Partial<Record<Metric,number|null>>;
type Schedule = {id:string; enabled:boolean; options:Options};
type ScheduleDraft = {id:string; isNew:boolean; options:Options};
// 搜索卡只有标题、价格和平台展示的想要人数，详情未确认前可打开原商品查看。
type SearchCandidate={item_id:string;title:string;price:string;want_label:string};
type Verification={at:number;reused:boolean;label:string};
type CheckResult={query:string;captured?:number;kept:boolean;items:Product[];entries:Record<string,Verification>};
type WebResults={query:string;captured?:number;minimum:string;maximum:string;cards:(SearchCandidate & {position:number;within_price:boolean})[]};
type Job = {id:number;kind:string;state:string;message:string;created:number;scheduled?:boolean;unverified?:SearchCandidate[];web_results?:WebResults|null;check_result?:CheckResult|null};
type Listing={item:string;target:string;batch:string;status?:string;row_status?:string;target_item?:string;error_message?:string;failure_kind?:string};
type Board={options:Options;schedules:Schedule[];categories:string[];topic_queries:Record<string,string>;jobs:Job[];manual_search:Job|null;active_manual:Job|null;
 prior_page?:Job|null;latest_check?:Job|null;pause?:{until:number;reason:string}|null;heat_history?:HeatHistory;snapshot:Snapshot|null;ranked:Product[];imports:Product[];listings:Listing[]};
const panel='rounded-2xl border border-slate-200 bg-white p-5 shadow-sm';
const field='mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900';
// 同一行的下拉框和输入框使用相同的边框盒高度。
const strategyField = field + ' block box-border h-10';
const button='rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 disabled:opacity-50';
const primary='rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50';
const days=['一','二','三','四','五','六','日'];
const states:Record<string,string>={queued:'排队中',running:'正在读取闲鱼',done:'已完成',partial:'部分完成',blocked:'读取已中断',failed:'失败'};
const post=(action:string,input:Record<string,unknown>={})=>runContractRequest(signal=>contractClient.POST('/api/v1/selection',{body:{action,...input},signal}));
const quote=(cell:string)=>'"'+cell.replace(/"/g,'""')+'"';

// 固定北京时间，使用两位月、日和 24 小时制，避免操作者的设备时区影响采集记录。
const captureClock = new Intl.DateTimeFormat('sv-SE', {
 timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit',
 hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23',
});

function ResultTime({label,captured,created}:{label:'选品'|'搜索'|'任务';captured?:number;created?:number}){
 const seconds=captured??created;
 const date=new Date(typeof seconds==='number' && seconds>0?seconds*1000:NaN);
 return <span className="inline-flex flex-wrap items-baseline gap-x-2">
   <span className="text-slate-500">{label}{captured==null&&created!=null?'发起时间':'时间'}</span>
   {Number.isFinite(date.getTime())?<time dateTime={date.toISOString()} title="北京时间" className="whitespace-nowrap font-bold tabular-nums text-slate-900">{captureClock.format(date).replace(':','：')} 秒</time>:<span>—</span>}
 </span>;
}

// snapshot 是榜单生成时的记录；账号昵称取自当前账号列表，历史快照也能单独显示。
function SnapshotSummary({snapshot, nickname}:{snapshot:Snapshot; nickname?:string}){
 const source = snapshot.source==='archive'?'历史采集':'云端采集';
 const account = snapshot.source==='archive'?'goofish-cli':nickname||snapshot.account;
 return <div className="mt-4 space-y-2 border-t border-slate-200 pt-3 text-sm">
  <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1.5">
   <ResultTime label="选品" captured={snapshot.captured}/>
   <span className="text-slate-600">{source}{account&&' · '+account}</span>
   <span className="text-slate-600">{metricLabels[snapshot.sort]}优先</span>
   {snapshot.partial&&<span className="font-medium text-amber-700">部分榜单</span>}
  </div>
  {snapshot.query_plan?.some(entry=>entry.source!=='custom')?<details className="text-sm text-slate-600">
   <summary className="cursor-pointer">自动发现 · 本轮选词 {snapshot.query_plan.length} 个</summary>
   <ul className="mt-2 space-y-1">{snapshot.query_plan.map(entry=><li key={entry.term} className="flex flex-wrap items-baseline gap-x-3">
    <span className="text-slate-500">{discoverySource[entry.source]}</span><span>{entry.term}</span>
    {entry.top_wants&&entry.top_wants.length>0&&<span className="text-xs text-slate-500">有想要的卖家 {entry.sellers} 位 · 最高{entry.top_wants.length}位分别 {entry.top_wants.join(' / ')} 人想要</span>}
   </li>)}</ul></details>:snapshot.query&&<div className="flex items-baseline gap-2 text-sm leading-6">
   <span className="shrink-0 text-slate-500">搜索词</span>
   <span className="min-w-0 break-words text-slate-600">{snapshot.query}</span>
  </div>}
 </div>;
}

// 共用选品和定时任务的策略字段，使两处的价格和控件排列一致。
function StrategyFields({form,categories,queries,onChange}:{
 form:Options; categories:string[]; queries:Record<string,string>; onChange:(options:Options)=>void
}){
 const update=<K extends keyof Options>(key:K,value:Options[K])=>onChange({...form,[key]:value});
 // 方向面板和全选框分别用于检测外部点击和展示部分选中状态。
 const directionsRef=useRef<HTMLDetailsElement>(null);
 const selectAllRef=useRef<HTMLInputElement>(null);
 const selected=form.topics;
 const keywordMode=Boolean(form.keyword.trim());
 const all=categories.length>0 && categories.every(topic=>selected.includes(topic));
 useEffect(()=>{
   if(selectAllRef.current) selectAllRef.current.indeterminate=selected.length>0 && !all;
 },[selected,all,keywordMode]);
 useEffect(()=>{
   // 标签文字可在复选框收到 click 前触发失焦；只在操作目标位于面板外时收起。
   const closeOutside=(event:Event)=>{
     const panel=directionsRef.current;
     if(panel?.open && event.target instanceof Node && !panel.contains(event.target)) panel.open=false;
   };
   document.addEventListener('pointerdown',closeOutside,true);
   document.addEventListener('focusin',closeOutside,true);
   return ()=>{
     document.removeEventListener('pointerdown',closeOutside,true);
     document.removeEventListener('focusin',closeOutside,true);
   };
 },[]);
 const summary=all?'全部方向':selected.length===1?selected[0]:selected.length?'已选 '+selected.length+' 个方向':'选择方向';
 return (<div className={'grid gap-3 text-sm text-slate-600 sm:grid-cols-2 '+(keywordMode?'xl:grid-cols-3':'xl:grid-cols-5')}>
   {!keywordMode&&<div>探索方向
    <details ref={directionsRef} className="relative" onKeyDown={e=>{if(e.key==='Escape'){e.currentTarget.open=false;e.currentTarget.querySelector('summary')?.focus()}}}>
     <summary aria-label={'探索方向 · '+summary} className={strategyField+' flex cursor-pointer list-none items-center justify-between [&::-webkit-details-marker]:hidden'}>
      {summary}<ChevronDown size={16} aria-hidden="true"/>
     </summary>
     <div className="absolute left-0 z-20 mt-1 max-h-80 overflow-y-auto w-72 max-w-[85vw] rounded-xl border border-slate-200 bg-white p-2 shadow-lg">
      <label className="flex items-center gap-2 border-b p-2"><input ref={selectAllRef} type="checkbox" checked={all} onChange={()=>update('topics',all?[]:[...categories])}/>全选</label>
      {categories.map(topic=><label key={topic} className="flex cursor-pointer items-center gap-2 rounded p-2 hover:bg-slate-50">
       <input type="checkbox" aria-label={topic} checked={selected.includes(topic)} onChange={e=>update('topics',e.target.checked?[...selected,topic]:selected.filter(t=>t!==topic))}/>
       <span>{topic}</span><span className="ml-auto text-xs text-slate-500">例：{queries[topic]}</span>
      </label>)}
     </div>
    </details>
   </div>}
   <label>闲鱼搜索词<input className={strategyField} placeholder="留空自动发现，填词仅搜该词" value={form.keyword} maxLength={80} onChange={e=>update('keyword',e.target.value)}/></label>
   <label>最低价（元）<input className={strategyField} type="number" min="0" step=".01" placeholder="不限" value={form.minimum} onChange={e=>update('minimum',e.target.value)}/></label>
   <label>最高价（元）<input className={strategyField} type="number" min="0" step=".01" placeholder="不限" value={form.maximum} onChange={e=>update('maximum',e.target.value)}/></label>
   {!keywordMode&&<label>热度排序
    <span className="relative block">
     <select className={strategyField + ' appearance-none pr-9'} value={form.sort} onChange={e=>update('sort',e.target.value as Metric)}>
      {Object.entries(metricLabels).map(([key,label])=><option key={key} value={key}>{label}优先</option>)}
     </select>
     <ChevronDown aria-hidden="true" size={16} className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" />
    </span>
   </label>}</div>);
}

// 发布记录按来源商品和目标账号显示，仅明确失败且可重试的记录开放重试。
function PublicationAction({listing, disabled, pending, error, onSubmit, onRefresh}:{
 listing?:Listing;disabled:boolean;pending:boolean;error?:string;onSubmit:()=>void;onRefresh:()=>void;
}){
 const failed=listing?.row_status==='failed';
 const active=isBatchInProgress(listing?.status);
 const completed=listing?.row_status==='success'&&Boolean(listing.target_item);
 const retry=failed&&!active&&!['uncertain_remote','validation','stock_permission_missing','copy_edit_unsupported'].includes(listing?.failure_kind||'');
 const message=failed
   ? (listing?.target_item?'闲鱼已创建商品，本地处理失败':'发布失败')+' · '+(listing?.error_message||'请查看发布记录')
   : active?'正在发布…':listing?.status==='preview'?'等待提交':completed?'已发布':listing?(listing.status?'发布状态 · '+batchStatusText(listing.status):'暂时无法读取原批次状态'):'';
 const canSubmit=!listing||listing.status==='preview'||retry;
 return <div className="flex min-w-0 max-w-full flex-col items-start gap-1.5 sm:max-w-xs sm:items-end">
   {message&&<span role="status" className={'break-words text-sm '+(failed?'text-red-700':completed?'text-emerald-700':'text-slate-600')}>{message}</span>}
   {error&&<span role="alert" className="text-sm text-red-700">{error}</span>}
   {listing?.target_item&&<a className="text-sm underline" href={'https://www.goofish.com/item?id='+encodeURIComponent(listing.target_item)} target="_blank" rel="noreferrer">查看闲鱼商品</a>}
   {canSubmit?<button className={button} disabled={disabled} onClick={onSubmit}>{pending?'正在提交…':retry?(listing?.target_item?'重试本地处理':'重试发布'):listing?'继续发布':'一键发布'}</button>
    :listing&&!completed&&!active&&<button className={button} disabled={disabled} onClick={onRefresh}>刷新状态</button>}
 </div>
}

function KeywordResults({results,created,previous}:{results:WebResults;created:number;previous:boolean}){
 const [inBudget,setInBudget]=useState(false);
 const budgetCards=results.cards.filter(card=>card.within_price);
 const visible=inBudget?budgetCards:results.cards;
 return <div className="mt-4 border-t border-slate-200 pt-3">
   <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-slate-600">
    <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
     <ResultTime label="搜索" captured={results.captured} created={created}/>
     <span><strong className="text-slate-900">{results.query}</strong> · {previous?'上次保存的首屏':'网页第 1 页，按闲鱼返回顺序'}</span>
    </div>
    <label className="flex items-center gap-2"><input type="checkbox" checked={inBudget} onChange={e=>setInBudget(e.target.checked)}/>
     只看本次价格范围（{results.minimum||'0'}～{results.maximum||'不限'} 元，{budgetCards.length} 件）</label>
   </div>
   {visible.length?<ol className="mt-3 divide-y">{visible.map(card=><li key={card.item_id} className="flex gap-3 py-3">
    <span className="min-w-6 text-sm tabular-nums text-slate-500">{card.position}</span>
    <div className="min-w-0 flex-1"><a href={'https://www.goofish.com/item?id='+encodeURIComponent(card.item_id)} target="_blank" rel="noreferrer" className="line-clamp-2 text-sm font-medium hover:underline">{card.title||'查看闲鱼商品'}</a>
     <p className="mt-1 text-xs text-slate-600">{card.price?'¥'+card.price.replace(/^[¥￥]/,''):'价格未显示'}　{card.want_label}</p></div>
   </li>)}</ol>:<p className="py-6 text-sm text-slate-500">{inBudget?'本页没有符合此价格范围的商品':'闲鱼网页本页未返回搜索商品'}</p>}
 </div>
}

export default function Selection(){
 const [board,setBoard]=useState<Board>(),[form,setForm]=useState<Options>();
 const [accounts,setAccounts]=useState<{id:string;nickname:string}[]>([]),[target,setTarget]=useState('');
 const [text,setText]=useState(''),[chosenTab,setTab]=useState<'web'|'ranked'|'checked'|'imports'|'trends'|'materials'|'trials'>();
 const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('');
 // 收起任务区时保留编辑中的排期，切换结果页签也不会丢失草稿。
 const [schedulesOpen,setSchedulesOpen]=useState(false);
 const [draft,setDraft]=useState<ScheduleDraft>();
 const [submittingSearch,setSubmittingSearch]=useState(false);
 const [publishing,setPublishing]=useState('');
 const publishLock=useRef(false);
 const [publishError,setPublishError]=useState({key:'',text:''});
 const mounted=useRef(true);
 const readVersion=useRef(0);
 const load=useCallback(async()=>{
   const version=++readVersion.current;
   const next=await runContractRequest(signal=>contractClient.GET('/api/v1/selection',{signal})) as unknown as Board;
   if(mounted.current&&version===readVersion.current){setBoard(next);setForm(prev=>prev??next.options)}
 },[]);
 useEffect(()=>{mounted.current=true;
   Promise.all([getAccountDetails(),getAccountOrder()]).then(([all,order])=>{
    if(!mounted.current)return;const sorted=sortAccounts(all,order);setAccounts(sorted.map(a=>({id:a.id,nickname:a.nickname||a.remark||a.id})));setTarget(sorted[0]?.id??'');
   }).catch(e=>setError(String(e)));
   load().catch(e=>setError(String(e)));
   return ()=>{mounted.current=false};
 },[load]);
 const watchItem=(item:string,selected:boolean)=>void perform(async()=>{await post('heat_watch',{item,selected})});
 const activeManual=board?.active_manual;
 const working=Boolean(activeManual)||board?.jobs.some(j=>['queued','running'].includes(j.state));
 const search=board?.manual_search;
 const page=search?.web_results?search:board?.prior_page;
 const web=page?.web_results;
 const check=board?.latest_check;
 const report=check?.check_result;
 const keywordMode=Boolean(form?.keyword.trim());
 const tab=keywordMode&&(chosenTab==null||chosenTab==='ranked'||chosenTab==='checked')?'web':(chosenTab==='web'&&!web)||(chosenTab==='checked'&&(!report?.kept||!report.items.length))?'ranked':chosenTab??(web?'web':'ranked');
 const searchActive=search?.state==='queued'||search?.state==='running';
 const searchLabel=submittingSearch?'正在提交…':searchActive?states[search.state]:form?.keyword.trim()?'搜索首屏':'立即选品';
 const shownProducts=tab==='checked'?report?.items??[]:tab==='imports'?board?.imports??[]:board?.ranked??[];
 const poll=working||board?.listings.some(entry=>entry.target===target&&isBatchInProgress(entry.status));
 useEffect(()=>{
   if(!poll)return;
   let stopped=false;
   let timer:ReturnType<typeof setTimeout>;
   async function refresh(){
     try{await load()}catch(cause){if(!stopped)setError(String(cause))}
     if(!stopped)timer=setTimeout(refresh,2500);
   }
   timer=setTimeout(refresh,2500);
   return ()=>{stopped=true;clearTimeout(timer)};
 },[poll,load]);
 function editDraft(options:Options) {
   setDraft(previous=>previous && {...previous,options});
 }
 function changeDay(day:number) {
   if(!draft)return;
   const {options}=draft;
   const selected=options.weekdays.includes(day)
     ? options.weekdays.filter(value=>value!==day)
     : [...options.weekdays,day].sort((a,b)=>a-b);
   editDraft({...options,weekdays:selected});
 }
 async function perform(fn:()=>Promise<void>){
   if(busy)return;setBusy(true);setError('');setMessage('');
   try{await fn();await load()}catch(e){setError(e instanceof Error?e.message:'请求失败')}finally{setBusy(false)}
 }
 async function startSearch(){
   if(!form||busy||submittingSearch||activeManual)return;
   setSubmittingSearch(true);setBusy(true);setError('');setMessage('');setTab(undefined);
   try {
     await post('search',{options:form});
     await load();
   } catch(cause) {
     setError(cause instanceof Error?cause.message:'提交失败，请刷新查看任务状态');
     await load().catch(()=>undefined);
   } finally {
     setSubmittingSearch(false);setBusy(false);
   }
 }
 async function publish(p:Product,listing?:Listing,source?:'rising'|'wanted'){
   if(!target||publishLock.current)return;
   const key=target+'/'+p.item_id;
   publishLock.current=true;setPublishing(key);setPublishError({key,text:''});
   try{
     let batch=listing?.batch;
     if(!batch){
       if(!p.images.length)throw Error('来源商品缺少可用图片');
       const headers=['账号ID','标题','描述','价格','库存','邮费模式','图片'];
       const row=[target,p.title,p.description||p.title,p.price,'1','none',p.images.join(';')];
       const file=new File(['\uFEFF'+headers.join(',')+'\r\n'+row.map(quote).join(',')],'选品-'+p.item_id+'.csv',{type:'text/csv;charset=utf-8'});
       const preview=await previewItemPublishBatch({file,defaultCookieId:target,fallbackCategory:{catId:'',catName:''}});
       if(preview.valid!==1)throw Error('预检未通过：'+(preview.rows[0]?.errors?.join('，')||'请核对标题、图片和价格'));
       const binding=await post('bind',{item:p.item_id,target,batch:preview.preview_id,...(source?{source}:{})});
       if(binding.batch!==preview.preview_id)return;
       batch=preview.preview_id;
     }
     const detail=await getItemPublishBatch(batch);
     if(detail.rows.length!==1||detail.rows[0].cookie_id!==target)throw Error('原批次的目标账号不一致');
     if(detail.status==='preview'&&(!listing||listing.status==='preview'))await startItemPublishBatch(batch);
     else if(listing?.row_status==='failed'&&canRetryBatch(detail)&&detail.rows[0].status==='failed')await retryFailedItemPublishBatch(batch);
   }catch(cause){setPublishError({key,text:cause instanceof Error?cause.message:'提交失败'})}
   finally{
     try{await load()}catch{setPublishError({key,text:'暂时无法读取最新发布状态，请刷新页面核对'})}
     publishLock.current=false;setPublishing('');
   }
 }
 return <main className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
  <header className="flex flex-wrap items-center justify-between gap-3"><h1 className="flex items-center gap-2 text-2xl font-semibold text-slate-900"><Compass size={25}/>选品推荐</h1><span className="text-sm text-slate-500">检索账号　{accounts[0]?.nickname||'—'}</span></header>
  {error&&<p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-800">{error}</p>}
  {message&&<p role="status" className="rounded-xl bg-emerald-50 p-3 text-sm text-emerald-800">{message}</p>}
  {!form||!board?<p>{error?'选品数据暂不可用':'正在读取选品策略…'}</p>:<>
  <section className={panel} aria-label="选品策略">
   <div className="mb-3 flex items-center justify-between gap-3">
    <h2 className="font-semibold">选品策略</h2>
    <button type="button" aria-expanded={schedulesOpen} aria-controls="selection-schedules"
     className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-sm font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
     onClick={()=>setSchedulesOpen(!schedulesOpen)}>
     <Clock size={15} aria-hidden="true"/>定时任务{board.schedules.length>0&&'（'+board.schedules.length+'）'}
     <ChevronDown size={14} aria-hidden="true" className={schedulesOpen?'rotate-180':''}/>
    </button>
   </div>
   <StrategyFields form={form} categories={board.categories} queries={board.topic_queries} onChange={setForm} />
   <div className="mt-4 flex flex-wrap gap-2">
    <button className={primary} disabled={busy||!!activeManual||!accounts.length||(!form.topics.length&&!form.keyword.trim())} onClick={startSearch} aria-busy={submittingSearch||searchActive}>
      {submittingSearch||searchActive?<LoaderCircle className="mr-1 inline animate-spin" size={14}/>:<Play className="mr-1 inline" size={14}/>}{searchLabel}
    </button>
    <button className={button} disabled={busy||(!form.topics.length&&!form.keyword.trim())} onClick={()=>perform(async()=>{await post('save_defaults',{options:form});setMessage('默认策略已保存')})}>保存默认策略</button>
   </div>
   <p className="mt-3 text-xs leading-5 text-slate-500">{form.keyword.trim()?'按闲鱼网页返回顺序展示第一页。':'从各搜索词的网页结果中按价格筛选，每轮最多核验 20 件商品详情。'}</p>
   <div aria-live="polite" aria-atomic="true" className="text-sm">
    {submittingSearch?<p className="mt-3 text-slate-600">正在提交选品任务…</p>:
     activeManual?.kind==='import'?<p className="mt-3 text-slate-600">正在导入分享商品，完成后可开始选品。</p>:
     search?<p className={'mt-3 rounded-lg px-3 py-2 '+(search.state==='failed'?'bg-red-50 text-red-800':['partial','blocked'].includes(search.state)?'bg-amber-50 text-amber-900':'bg-slate-50 text-slate-700')}>
      {search.state==='queued'?'任务已提交，正在等待执行':search.state==='running'?(search.message||'正在用 '+(accounts[0]?.nickname||'当前账号')+' 读取闲鱼商品…'):
       (search.scheduled?'定时搜索 · ':'')+(search.web_results&&['done','partial'].includes(search.state)?'已保存闲鱼网页首屏 '+search.web_results.cards.length+' 件':(search.state==='failed'?'选品失败':search.state==='done'?'选品完成':states[search.state])+' · '+search.message)}
      {!web&&!keywordMode&&search.state==='blocked'&&board.snapshot&&board.snapshot.captured<search.created&&' 当前展示上次保存的 '+board.ranked.length+' 件商品。'}
      {['queued','running','failed','blocked'].includes(search.state)&&<span className="ml-3 inline-block"><ResultTime label="任务" created={search.created}/></span>}
     </p>:null}
    {board.pause && board.pause.until*1000>Date.now() && <p className="mt-2 text-sm text-amber-800">{board.pause.reason}。选品请求暂停至 {captureClock.format(new Date(board.pause.until*1000))}（北京时间），保存的结果仍可查看。</p>}
    {!web&&!keywordMode&&!!search?.unverified?.length && !submittingSearch && (!activeManual || activeManual.id===search.id) &&
     <details key={search.id} className="mt-2 rounded-lg border border-slate-200 px-3 py-2">
      <summary className="cursor-pointer text-sm font-medium text-slate-800">本轮搜索候选 · {search.unverified.length} 件（详情待核验）</summary>
      <ul className="mt-2 divide-y">{search.unverified.map(card=><li key={card.item_id} className="py-2">
       <a href={'https://www.goofish.com/item?id='+encodeURIComponent(card.item_id)} target="_blank" rel="noreferrer" className="text-sm hover:underline">{card.title} <ExternalLink className="inline" size={12}/></a>
       <p className="mt-1 text-xs text-slate-600">¥{card.price.replace(/^[¥￥]/,'')}　{card.want_label}</p>
      </li>)}</ul>
     </details>}
   </div>
   <div id="selection-schedules" hidden={!schedulesOpen} className="mt-4 border-t border-slate-200 pt-4">
   <div className="flex flex-wrap items-center justify-between gap-3">
    <div className="flex items-baseline gap-2"><h2 className="font-semibold">定时任务</h2><span className="text-xs text-slate-500">北京时间</span></div>
    <button type="button" className={button} disabled={busy||!!draft} onClick={()=>setDraft({
     id:crypto.randomUUID(),isNew:true,options:{...form,weekdays:[],at:'09:00'}
    })}>添加定时任务</button>
   </div>
   {board.schedules.length>0 ? <ul className="mt-3 divide-y divide-slate-100">{board.schedules.map(task=>(
    <li key={task.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
     <div><p className="font-medium text-slate-900">{'周'+task.options.weekdays.map(d=>days[d]).join('、周')}　{task.options.at}
      {!task.enabled&&<span className="ml-2 text-xs text-slate-500">已暂停</span>}</p>
      <p className="mt-1 text-sm text-slate-600">{task.options.keyword.trim()?'关键词：'+task.options.keyword.trim():(task.options.topics.length===board.categories.length?'全部方向':task.options.topics.join('、'))+' · 自动发现'} · {task.options.minimum||'0'} 元起{task.options.maximum&&'，最高 '+task.options.maximum+' 元'}{!task.options.keyword.trim()&&' · '+metricLabels[task.options.sort]+'优先'}</p></div>
     <div className="flex flex-wrap gap-2"><button type="button" className={button} disabled={busy||!!draft} onClick={()=>setDraft({id:task.id,isNew:false,options:{...task.options}})}>编辑</button>
      <button type="button" className={button} disabled={busy||!!draft} onClick={()=>perform(async()=>{await post('toggle_schedule',{id:task.id,enabled:!task.enabled})})}>{task.enabled?'暂停':'启用'}</button>
      <button type="button" className={button} disabled={busy||!!draft} onClick={()=>perform(async()=>{await post('delete_schedule',{id:task.id})})}>删除</button>
     </div>
    </li>))}</ul> : !draft&&<p className="mt-3 text-sm text-slate-500">暂无定时任务</p>}
   {draft&&<div className="mt-4 space-y-4 rounded-xl border border-slate-200 p-4" role="group" aria-label="定时任务设置">
    <h3 className="text-sm font-semibold">{draft.isNew?'新增任务':'编辑任务'}</h3>
    <StrategyFields form={draft.options} categories={board.categories} queries={board.topic_queries} onChange={editDraft}/>
    <div className="flex flex-wrap items-center gap-2">
     <span className="mr-1 text-sm text-slate-600">每周</span>
     {days.map((day,index)=><button key={day} type="button" aria-label={'星期'+day} aria-pressed={draft.options.weekdays.includes(index)} className={draft.options.weekdays.includes(index)?primary:button} onClick={()=>changeDay(index)}>{day}</button>)}
     <label className="ml-1 text-sm text-slate-600">执行时间 <input type="time" className="ml-1 h-10 rounded-lg border border-slate-300 px-2" value={draft.options.at} onChange={e=>editDraft({...draft.options,at:e.target.value})}/></label>
    </div>
    <div className="flex justify-end gap-2"><button type="button" className={button} disabled={busy} onClick={()=>setDraft(undefined)}>取消</button>
     <button type="button" className={primary} disabled={busy||(!draft.options.topics.length&&!draft.options.keyword.trim())||!draft.options.weekdays.length||!draft.options.at} onClick={()=>perform(async()=>{
      await post(draft.isNew?'create_schedule':'edit_schedule',{id:draft.id,options:draft.options});
      setDraft(undefined);setMessage('定时任务已保存');
     })}>保存任务</button></div>
   </div>}
   </div>
  </section>
  <section className={panel}><div className="flex flex-wrap items-center justify-between gap-3">
   <div className="flex flex-wrap gap-2">{board.heat_history?.directions&&<button type="button" aria-pressed={tab==='materials'} className={tab==='materials'?primary:button} onClick={()=>setTab('materials')}>近 3 天升温的资料方向</button>}{web&&<button type="button" aria-pressed={tab==='web'} className={tab==='web'?primary:button} onClick={()=>setTab('web')}>闲鱼网页结果 {web.cards.length}</button>}{(['ranked','imports'] as const).filter(k=>k!=='ranked'||!keywordMode).map(k=><button key={k} aria-pressed={tab===k} className={tab===k?primary:button} onClick={()=>setTab(k)}>{k==='ranked'?'虚拟商品热度榜':'分享导入'} {board[k].length}</button>)}{!keywordMode&&report?.kept&&report.items.length>0&&<button type="button" aria-pressed={tab==='checked'} className={tab==='checked'?primary:button} onClick={()=>setTab('checked')}>本轮核验 {report.items.length}</button>}{board.heat_history&&<button type="button" aria-pressed={tab==='trends'} className={tab==='trends'?primary:button} onClick={()=>setTab('trends')}>近期升温</button>}{board.heat_history?.directions&&<button type="button" aria-pressed={tab==='trials'} className={tab==='trials'?primary:button} onClick={()=>setTab('trials')}>7 天试卖对比</button>}</div>
   {(tab==='ranked'||tab==='imports'||tab==='checked'||tab==='materials'||tab==='trials')&&<label className="text-sm text-slate-600">{tab==='trials'?'试卖账号':'发布到'} <select className="ml-1 rounded-lg border p-2" value={target} onChange={e=>setTarget(e.target.value)}>{accounts.map(a=><option key={a.id} value={a.id}>{a.nickname}</option>)}</select></label>}</div>
   {tab==='imports'&&<form className="mt-4 flex flex-wrap items-center gap-2" onSubmit={event=>{
     // 回车和按钮共用同一提交条件，防止轮询期间重复创建导入任务。
     event.preventDefault();
     if(busy||working||!text.trim())return;
     void perform(async()=>{await post('import',{text});setText('')});
   }}>
    <label htmlFor="selection-share" className="sr-only">闲鱼商品链接或分享文本</label>
    <input id="selection-share" className="h-10 min-w-0 flex-1 rounded-lg border border-slate-300 px-3 text-sm" value={text} onChange={event=>setText(event.target.value)} placeholder="粘贴闲鱼商品链接或分享文本"/>
    <button type="submit" className={button+' h-10 shrink-0'} disabled={busy||working||!text.trim()}>解析商品</button>
   </form>}
   {board.jobs[0]&&((tab==='imports'&&board.jobs[0].kind==='import')||(tab==='ranked'&&board.jobs[0].kind==='search'))&&board.jobs[0].id!==search?.id&&<p role="status" className="mt-3 text-sm text-slate-600">{board.jobs[0].kind==='search'?'最近选品':'最近导入'} · {states[board.jobs[0].state]}　{board.jobs[0].message}</p>}
   {tab==='ranked'&&board.snapshot&&<SnapshotSummary snapshot={board.snapshot}
    nickname={accounts.find(account=>account.id===board.snapshot?.account)?.nickname}/>}
   {tab==='checked'&&report&&<div className="mt-3 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm text-slate-600"><ResultTime label="选品" captured={report.captured} created={check?.created}/><span>{report.query} · 本轮符合策略的商品</span></div>}
   {tab==='materials'&&board.heat_history?.directions?<MaterialBoard data={board.heat_history.directions} renderAction={item=>{
    const listing=board.listings.find(r=>r.item===item&&r.target===target),key=target+'/'+item;
    return <PublicationAction listing={listing} pending={publishing===key} disabled={!target||busy||!!publishing}
     error={publishError.key===key?publishError.text:undefined} onRefresh={()=>void load().catch(e=>setError(String(e)))}
     onSubmit={()=>void post('material_product',{item}).then(r=>publish(r.product as Product,listing,'rising')).catch(e=>setError(String(e)))}/>;
   }}/>:tab==='trials'?<TrialReport key={target} target={target} call={post}/>:tab==='web'?(web&&page?<KeywordResults key={page.id} results={web} created={page.created} previous={page.id!==search?.id}/>:<p className="py-6 text-sm text-slate-500">点击搜索首屏查看闲鱼网页结果</p>):tab==='trends'?board.heat_history&&<HeatTrends history={board.heat_history} busy={busy||!!activeManual} onWatch={watchItem}
     onEnable={enabled=>void perform(async()=>{await post('heat_enable',{enabled})})}
     onReview={()=>void perform(async()=>{await post('heat_review')})}/>:!shownProducts.length?<div className="py-9 text-center text-sm text-slate-500"><Search className="mx-auto mb-2" size={21}/>{tab==='imports'?'还没有导入商品':'暂无符合条件的虚拟商品热度记录'}</div>:
   <ul className="mt-3 divide-y">{shownProducts.map(p=>{
    const listing=board.listings.find(x=>x.item===p.item_id&&x.target===target);
    const key=target+'/'+p.item_id;
    return <li key={p.item_id} className="flex flex-wrap items-center gap-3 py-3">{p.images[0]&&<img src={p.images[0]} loading="lazy" referrerPolicy="no-referrer" className="h-14 w-14 rounded object-cover" alt=""/>}
   <div className="min-w-40 flex-1"><a className="font-medium" href={p.url} target="_blank" rel="noreferrer">{p.title} <ExternalLink className="inline" size={13}/></a><p className="mt-1 text-sm text-slate-600">¥{p.price}　<a href={p.seller_url} target="_blank" rel="noreferrer">{p.seller||p.seller_url}</a></p>
   {tab!=='imports'&&<p className="mt-1 flex flex-wrap gap-x-4 text-sm tabular-nums text-slate-700">
    {(Object.keys(metricLabels) as Metric[]).map(k=><span key={k}>{metricLabels[k]} {p[k]==null?'—':p[k].toLocaleString('zh-CN')}</span>)}
   </p>}{tab!=='imports'&&p.file_evidence&&<p className="mt-1 text-xs text-slate-500">{p.category&&'闲鱼商品分类 · '+p.category+'　'}卖家描述含「{p.file_evidence}」</p>}{tab!=='imports'&&p.detail_checked_at&&<p className="mt-1 text-xs text-slate-500">{tab==='checked'&&report?.entries[p.item_id]?.label+' · '}{p.detail_reused?'复用核验':'核验时间'} {captureClock.format(new Date(p.detail_checked_at*1000))}</p>}</div>
   {board.heat_history&&p.file_evidence&&<button type="button" className={button}
     disabled={busy||(!board.heat_history.watched.includes(p.item_id)&&board.heat_history.watched.length>=10)}
     onClick={()=>watchItem(p.item_id,!board.heat_history?.watched.includes(p.item_id))}>{board.heat_history.watched.includes(p.item_id)?'移出观察':'加入观察'}</button>}
   <PublicationAction listing={listing} pending={publishing===key} disabled={!target||busy||Boolean(publishing)}
    error={publishError.key===key?publishError.text:undefined} onSubmit={()=>void publish(p,listing,tab==='ranked'&&board.snapshot?.sort==='want_count'?'wanted':undefined)}
    onRefresh={()=>void load().catch(cause=>setPublishError({key,text:String(cause)}))}/>
   {tab==='imports'&&<button type="button" className="rounded-lg px-3 py-2 text-sm text-red-700 hover:bg-red-50 disabled:opacity-50"
    disabled={busy||Boolean(publishing)} onClick={()=>{
     if(window.confirm('从分享导入列表删除「'+p.title+'」？'))
       void perform(async()=>{await post('delete_import',{item:p.item_id});setMessage('已删除导入记录')});
    }}>删除</button>}</li>})}</ul>}</section>
  </>}</main>
}
