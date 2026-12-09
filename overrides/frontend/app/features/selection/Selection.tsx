import {useCallback, useEffect, useRef, useState} from 'react';
import {MaterialBoard,TrialReport} from './MaterialBoard';
import SampleHistory from './SampleHistory';
import HeatTrends, {type HeatHistory} from './HeatTrends';
import {Clock, ChevronDown, Compass, ExternalLink, Search} from 'lucide-react';
import {contractClient,runContractRequest} from '../../../shared/api-contract/client';
import {getAccountDetails} from '../accounts/api';
import {getAccountOrder,sortAccounts} from '../accounts/accountOrder';
import {getItemPublishBatch,previewItemPublishBatch,retryFailedItemPublishBatch,startItemPublishBatch} from '../items/api';

import {batchStatusText,canRetryBatch,isBatchInProgress} from '../items/batchState';

const metricLabels={want_count:'想要',collect_count:'收藏',browse_count:'浏览'} as const;
type Metric=keyof typeof metricLabels;
// 历史榜单的时间和排序沿用原采集记录。
type Snapshot={partial?:boolean;source:'cloud'|'archive'; account?:string; sort:Metric; captured:number};
type Options={minimum:string;maximum:string;sort:Metric;weekdays:number[];at:string};
type Product={item_id:string;title:string;description:string;price:string;images:string[];seller:string;seller_url:string;url:string;status:string;category?:string;file_evidence?:string;detail_checked_at?:number;detail_reused?:boolean} & Partial<Record<Metric,number|null>>;
type Schedule = {id:string; enabled:boolean; options:Options};
type ScheduleDraft = {id:string; isNew:boolean; options:Options};
type Job = {id:number;kind:string;state:string;message:string;created:number};
type Listing={item:string;target:string;batch:string;status?:string;row_status?:string;target_item?:string;error_message?:string;failure_kind?:string};
// 样本统计以当前用户实际见过的商品 ID 去重，缺指标单独显示。
type SampleBoard={sort:Metric;minimum:string;maximum:string;total:number;checked:number;eligible:number;missing:number;captured?:number|null;page?:number;page_size?:number;pages?:number;items:Product[]};
type Board={history_total?:number;sample_hold?:string|null;sample_board?:SampleBoard;sample_job?:Job|null;options:Options;schedules:Schedule[];ranking_source:{available:boolean;reason:string;items?:Product[];total?:number;eligible?:number;missing?:number;as_of?:number;source_url?:string};jobs:Job[];active_manual:Job|null;
 pause?:{until:number;reason:string}|null;heat_history?:HeatHistory;snapshot:Snapshot|null;ranked:Product[];imports:Product[];listings:Listing[]};
const panel='rounded-2xl border border-slate-200 bg-white p-5 shadow-sm';
const field='mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900';
// 同一行的下拉框和输入框使用相同的边框盒高度。
const strategyField = field + ' block box-border h-10';
const button='rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 disabled:opacity-50';
const primary='rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50';
// 结果页签以底部线条标记当前视图，与发布和采集操作区分。
const resultTab='inline-flex min-h-12 shrink-0 items-center gap-1.5 border-b-2 border-transparent text-sm font-medium text-slate-500 transition-colors hover:text-slate-900 aria-pressed:border-slate-900 aria-pressed:text-slate-900';
const days=['一','二','三','四','五','六','日'];
// 商品列表每页展示十件，样本榜由服务器仅返回当前页的完整详情。
const pageSize=10;
const states:Record<string,string>={queued:'排队中',running:'正在读取闲鱼',done:'已完成',partial:'部分完成',blocked:'读取已中断',failed:'失败'};
const post=(action:string,input:Record<string,unknown>={})=>runContractRequest(signal=>contractClient.POST('/api/v1/selection',{body:{action,...input},signal}));
const quote=(cell:string)=>'"'+cell.replace(/"/g,'""')+'"';

// 固定北京时间，使用两位月、日和 24 小时制，避免操作者的设备时区影响采集记录。
const captureClock = new Intl.DateTimeFormat('sv-SE', {
 timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit',
 hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23',
});

function ResultTime({label,captured,created}:{label:'选品'|'搜索'|'任务'|'首页采集';captured?:number;created?:number}){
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

   {snapshot.partial&&<span className="font-medium text-amber-700">部分榜单</span>}
  </div>
 </div>;
}

// 共用选品和定时任务的策略字段，使两处的价格和控件排列一致。
function StrategyFields({form,onChange}:{form:Options;onChange:(options:Options)=>void}){
 // 更新当前表单中的单个价格或排序字段，同一组件也用于保存排期。
 const update=<K extends keyof Options>(key:K,value:Options[K])=>onChange({...form,[key]:value});
 return <div className="grid w-full min-w-0 grid-cols-2 gap-3 text-sm text-slate-600 sm:w-auto sm:grid-cols-[8.5rem_8.5rem_11rem]">
   <label>最低价（元）<input className={strategyField} type="number" min="0" step=".01" placeholder="不限" value={form.minimum} onChange={e=>update('minimum',e.target.value)}/></label>
   <label>最高价（元）<input className={strategyField} type="number" min="0" step=".01" placeholder="不限" value={form.maximum} onChange={e=>update('maximum',e.target.value)}/></label>
   <label className="col-span-2 sm:col-span-1">热度排序
    <span className="relative block">
     <select className={strategyField + ' appearance-none pr-9'} value={form.sort} onChange={e=>update('sort',e.target.value as Metric)}>
      {Object.entries(metricLabels).map(([key,label])=><option key={key} value={key}>{label}优先</option>)}
     </select>
     <ChevronDown aria-hidden="true" size={16} className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" />
    </span>
   </label></div>;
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

export default function Selection(){
 const [board,setBoard]=useState<Board>(),[form,setForm]=useState<Options>();
 const [accounts,setAccounts]=useState<{id:string;nickname:string}[]>([]),[target,setTarget]=useState('');
 const [text,setText]=useState(''),[chosenTab,setTab]=useState<'sample'|'global'|'ranked'|'imports'|'trends'|'materials'|'trials'>();
 const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('');
 // 收起任务区时保留编辑中的排期，切换结果页签也不会丢失草稿。
 const [schedulesOpen,setSchedulesOpen]=useState(false);
 // 辅助分析入口收进菜单，分享导入固定放在顶部操作区。
 const [analysisOpen,setAnalysisOpen]=useState(false);
 // 本地列表页码与服务端样本页码分别由当前列表和读取请求持有。
 const [listPage,setListPage]=useState(1);
 const samplePage=useRef(1);
 const [legacyOpen,setLegacyOpen]=useState(false);
 // 打开分享导入后将输入焦点放到粘贴框。
 const shareInput=useRef<HTMLInputElement>(null);
 const [draft,setDraft]=useState<ScheduleDraft>();
 const [publishing,setPublishing]=useState('');
 const publishLock=useRef(false);
 const [publishError,setPublishError]=useState({key:'',text:''});
 const mounted=useRef(true);
 const readVersion=useRef(0);
 const load=useCallback(async()=>{
   const version=++readVersion.current;
   const next=(samplePage.current===1
    ?await runContractRequest(signal=>contractClient.GET('/api/v1/selection',{signal}))
    :await post('sample_page',{page:samplePage.current})) as unknown as Board;
   if(mounted.current&&version===readVersion.current){setBoard(next);setForm(prev=>prev??next.options);samplePage.current=next.sample_board?.page??1}
 },[]);
 useEffect(()=>{mounted.current=true;
   Promise.all([getAccountDetails(),getAccountOrder()]).then(([all,order])=>{
    if(!mounted.current)return;const sorted=sortAccounts(all,order);setAccounts(sorted.map(a=>({id:a.id,nickname:a.nickname||a.remark||a.id})));setTarget(sorted[0]?.id??'');
   }).catch(e=>setError(String(e)));
   load().catch(e=>setError(String(e)));
   return ()=>{mounted.current=false};
 },[load]);
 const watchItem=(item:string,selected:boolean)=>void perform(async()=>{await post('heat_watch',{item,selected})});
 const savedItems=new Set([...(board?.heat_history?.watched??[]),...(board?.heat_history?.saved_visible??[]),...(board?.heat_history?.candidates??[]).map(row=>row.item)]);
 const activeManual=board?.active_manual;
 const working=Boolean(activeManual)||board?.jobs.some(j=>['queued','running'].includes(j.state));
 // 全站来源在当前策略下有上榜商品时才开放入口，刷新后空榜回到样本。
 const hasGlobalResults=Boolean(board?.ranking_source?.available&&board.ranking_source.items?.length);
 const tab=chosenTab&&chosenTab!=='global'?chosenTab:hasGlobalResults?'global':'sample';
 const shownProducts=tab==='sample'?board?.sample_board?.items??[]:tab==='global'?board?.ranking_source?.items??[]:tab==='imports'?board?.imports??[]:board?.ranked??[];
 // 样本沿用服务器的全局排名，其余已加载列表按当前页切片。
 const productCount=tab==='sample'&&board?.sample_board?board.sample_board.eligible-board.sample_board.missing:shownProducts.length;
 const totalPages=tab==='sample'?board?.sample_board?.pages??1:Math.max(1,Math.ceil(productCount/pageSize));
 const currentPage=tab==='sample'?board?.sample_board?.page??1:Math.min(listPage,totalPages);
 const pageProducts=tab==='sample'?shownProducts:shownProducts.slice((currentPage-1)*pageSize,currentPage*pageSize);
 const showLegacy=board?.history_total===undefined||legacyOpen;
 const listVisible=(tab!=='ranked'||showLegacy)&&['sample','global','ranked','imports'].includes(tab);
 useEffect(()=>{setListPage(1);setAnalysisOpen(false);if(tab==='imports')shareInput.current?.focus()},[tab]);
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
  <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
   <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
    <h1 className="flex items-center gap-2 text-2xl font-semibold text-slate-900"><Compass size={25}/>选品推荐</h1>
    <span className="text-sm text-slate-500">采集账号　<span className="font-medium text-slate-700">{accounts[0]?.nickname||'—'}</span></span>
   </div>
   <div className="flex flex-wrap items-center gap-2">
    <button type="button" className={primary+' h-10'} disabled={!board||busy||working} onClick={()=>{setTab('imports');shareInput.current?.focus()}}>分享导入</button>
    <button type="button" className={button+' h-10'} disabled={!form||busy||working} onClick={()=>void perform(async()=>{
     await post('sample',{options:form!});samplePage.current=1;setTab('sample');setMessage('采集任务已提交');
    })}>{working&&board?.sample_job&&['queued','running'].includes(board.sample_job.state)?'正在采集…':'立即采集'}</button>
   </div>
  </header>
  {error&&<p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-800">{error}</p>}
  {message&&<p role="status" className="rounded-xl bg-emerald-50 p-3 text-sm text-emerald-800">{message}</p>}
  {!form||!board?<p>{error?'选品数据暂不可用':'正在读取选品策略…'}</p>:<>
  <section className={panel} aria-label="选品策略">
   <div className="mb-3 flex items-center justify-between gap-3">
    <h2 className="font-semibold">选品策略</h2>

   </div>
   <div className="flex flex-wrap items-end gap-3 sm:gap-4">
    <StrategyFields form={form} onChange={setForm} />
    <button className={button+' h-10 shrink-0'} disabled={busy} onClick={()=>perform(async()=>{await post('save_defaults',{options:form});setMessage('默认策略已保存')})}>保存默认策略</button>
   </div>
   {board.sample_hold&&!board.pause&&<p role="status" className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">定时采集已暂停。确认账号可正常访问闲鱼后，可点击立即采集恢复。</p>}
   {board.pause&&<p role="status" className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">{board.pause.reason}，暂停至 {captureClock.format(new Date(board.pause.until*1000))}</p>}

  </section>
  <section className={panel}><div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-slate-200">
   <div className="-mb-px flex flex-wrap items-center gap-x-5">
    {tab==='sample'&&!hasGlobalResults
     ?<h2 className="flex min-h-12 items-center font-semibold text-slate-900">采集热度榜</h2>
     :<button type="button" aria-pressed={tab==='sample'} className={resultTab} onClick={()=>setTab('sample')}>采集热度榜</button>}
    {hasGlobalResults&&<button type="button" aria-pressed={tab==='global'} className={resultTab} onClick={()=>setTab('global')}>全站网盘发货热榜</button>}
    {(['ranked','imports'] as const).map(k=><button key={k} aria-pressed={tab===k} className={resultTab} onClick={()=>setTab(k)}>{k==='ranked'?'历史采集':'已导入'} {k==='ranked'&&board.history_total!==undefined?board.history_total+' 批':board[k].length}</button>)}
    {board.heat_history&&<button type="button" aria-pressed={tab==='trends'} className={resultTab} onClick={()=>setTab('trends')}>近期升温</button>}
    {board.heat_history?.directions&&<div className="relative">
     <button type="button" className={resultTab} aria-pressed={tab==='materials'||tab==='trials'} aria-expanded={analysisOpen} aria-controls="selection-more-analysis" onClick={()=>setAnalysisOpen(!analysisOpen)}>
      {tab==='materials'?'资料方向':tab==='trials'?'试卖对比':'更多分析'}<ChevronDown size={14} aria-hidden="true"/>
     </button>
     {analysisOpen&&<div id="selection-more-analysis" className="absolute right-0 z-10 mt-2 w-56 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg">
      <button type="button" className="block w-full rounded-lg px-3 py-2 text-left text-sm text-slate-700 hover:bg-slate-50" onClick={()=>{setTab('materials');setAnalysisOpen(false)}}>近 3 天升温的资料方向</button>
      <button type="button" className="block w-full rounded-lg px-3 py-2 text-left text-sm text-slate-700 hover:bg-slate-50" onClick={()=>{setTab('trials');setAnalysisOpen(false)}}>7 天试卖对比</button>
     </div>}
    </div>}</div>
   {(((tab==='global'||tab==='sample')&&shownProducts.length>0)||(tab==='ranked'&&showLegacy&&shownProducts.length>0)||tab==='imports'||tab==='materials'||tab==='trials')&&<label className="mb-2 flex shrink-0 items-center gap-2 text-sm text-slate-500">{tab==='trials'?'试卖账号':'发布到'} <select className="h-10 w-36 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900" value={target} onChange={e=>setTarget(e.target.value)}>{accounts.map(a=><option key={a.id} value={a.id}>{a.nickname}</option>)}</select></label>}</div>
   {tab==='imports'&&<form className="mt-4 flex flex-wrap items-center gap-2" onSubmit={event=>{
     // 回车和按钮共用同一提交条件，防止轮询期间重复创建导入任务。
     event.preventDefault();
     if(busy||working||!text.trim())return;
     void perform(async()=>{await post('import',{text});setText('')});
   }}>
    <label htmlFor="selection-share" className="sr-only">闲鱼商品链接或分享文本</label>
    <input ref={shareInput} id="selection-share" className="h-10 min-w-0 flex-1 rounded-lg border border-slate-300 px-3 text-sm" value={text} onChange={event=>setText(event.target.value)} placeholder="粘贴闲鱼商品链接或分享文本"/>
    <button type="submit" className={button+' h-10 shrink-0'} disabled={busy||working||!text.trim()}>解析商品</button>
   </form>}
   {tab==='imports'&&board.jobs[0]?.kind==='import'&&<p role="status" className="mt-3 text-sm text-slate-600">最近导入 · {states[board.jobs[0].state]}　{board.jobs[0].message}</p>}
   {tab==='sample'&&<div className="mt-3">
    <div className="flex flex-wrap items-center gap-2">    <button type="button" aria-expanded={schedulesOpen} aria-controls="selection-schedules"
     className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-sm font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
     onClick={()=>setSchedulesOpen(!schedulesOpen)}>
     <Clock size={15} aria-hidden="true"/>定时采集{board.schedules.length>0&&'（'+board.schedules.length+'）'}
     <ChevronDown size={14} aria-hidden="true" className={schedulesOpen?'rotate-180':''}/>
    </button>
    {board.schedules.filter(s=>s.enabled).map(s=><span className="text-xs text-slate-500" key={s.id}>{s.options.weekdays.length===7?'每天':'周'+s.options.weekdays.map(d=>days[d]).join('、')}{' '+s.options.at+' 北京时间'}</span>)}</div>
   <div id="selection-schedules" hidden={!schedulesOpen} className="mt-4 border-t border-slate-200 pt-4">
   <div className="flex flex-wrap items-center justify-between gap-3">
    <div className="flex items-baseline gap-2"><h2 className="font-semibold">定时任务</h2><span className="text-xs text-slate-500">北京时间 · 重点复查另在 09:00、21:00 执行</span></div>
    <button type="button" className={button} disabled={busy||!!draft} onClick={()=>setDraft({
     id:crypto.randomUUID(),isNew:true,options:{...form,weekdays:[0,1,2,3,4,5,6],at:'10:30'}
    })}>添加定时任务</button>
   </div>
   {board.schedules.length>0 ? <ul className="mt-3 divide-y divide-slate-100">{board.schedules.map(task=>(
    <li key={task.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
     <div><p className="font-medium text-slate-900">{'周'+task.options.weekdays.map(d=>days[d]).join('、周')}　{task.options.at}
      {!task.enabled&&<span className="ml-2 text-xs text-slate-500">已暂停</span>}</p>
      <p className="mt-1 text-sm text-slate-600">{task.options.minimum||'0'} 元起{task.options.maximum&&'，最高 '+task.options.maximum+' 元'} · {metricLabels[task.options.sort]}优先</p></div>
     <div className="flex flex-wrap gap-2"><button type="button" className={button} disabled={busy||!!draft} onClick={()=>setDraft({id:task.id,isNew:false,options:{...task.options}})}>编辑</button>
      <button type="button" className={button} disabled={busy||!!draft} onClick={()=>perform(async()=>{await post('toggle_schedule',{id:task.id,enabled:!task.enabled})})}>{task.enabled?'暂停':'启用'}</button>
      <button type="button" className={button} disabled={busy||!!draft} onClick={()=>perform(async()=>{await post('delete_schedule',{id:task.id})})}>删除</button>
     </div>
    </li>))}</ul> : !draft&&<p className="mt-3 text-sm text-slate-500">暂无定时任务</p>}
   {draft&&<div className="mt-4 space-y-4 rounded-xl border border-slate-200 p-4" role="group" aria-label="定时任务设置">
    <h3 className="text-sm font-semibold">{draft.isNew?'新增任务':'编辑任务'}</h3>
    <StrategyFields form={draft.options} onChange={editDraft}/>
    <div className="flex flex-wrap items-center gap-2">
     <span className="mr-1 text-sm text-slate-600">每周</span>
     {days.map((day,index)=><button key={day} type="button" aria-label={'星期'+day} aria-pressed={draft.options.weekdays.includes(index)} className={draft.options.weekdays.includes(index)?primary:button} onClick={()=>changeDay(index)}>{day}</button>)}
     <label className="ml-1 text-sm text-slate-600">执行时间 <input type="time" className="ml-1 h-10 rounded-lg border border-slate-300 px-2" value={draft.options.at} onChange={e=>editDraft({...draft.options,at:e.target.value})}/></label>
    </div>
    <div className="flex justify-end gap-2"><button type="button" className={button} disabled={busy} onClick={()=>setDraft(undefined)}>取消</button>
     <button type="button" className={primary} disabled={busy||!draft.options.weekdays.length||!draft.options.at} onClick={()=>perform(async()=>{
      await post(draft.isNew?'create_schedule':'edit_schedule',{id:draft.id,options:draft.options,scope:"sample"});
      setDraft(undefined);setMessage('定时任务已保存');
     })}>保存任务</button></div>
   </div>}
   </div></div>}
   {tab==='sample'&&board.sample_board&&<div className="mt-4 space-y-3 rounded-xl bg-slate-50 p-3 text-sm text-slate-600 sm:p-4">
    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
    <p>累计看到 {board.sample_board.total} 件 · 已有详情 {board.sample_board.checked} 件 · 符合价格和网盘发货条件 <strong className="font-semibold text-slate-900">{board.sample_board.eligible} 件</strong>
     {board.sample_board.missing>0&&' · 缺少'+metricLabels[board.sample_board.sort]+'数据 '+board.sample_board.missing+' 件'}</p>
    <span className="text-slate-500">{board.sample_board.minimum||'0'}～{board.sample_board.maximum||'不限'} 元 · {metricLabels[board.sample_board.sort]}优先</span>
    </div>
    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 border-t border-slate-200/70 pt-3">
     {board.sample_board.captured&&<ResultTime label="首页采集" captured={board.sample_board.captured}/>}
     {board.sample_job&&<details className="group w-full sm:w-auto sm:max-w-[55%]">
      <summary className="flex cursor-pointer list-none items-center gap-2 text-slate-600 hover:text-slate-900 sm:justify-end [&::-webkit-details-marker]:hidden">
       <span role="status">最近采集 · {states[board.sample_job.state]}</span><ChevronDown size={14} aria-hidden="true" className="shrink-0 transition-transform group-open:rotate-180"/>
      </summary>
      <p className="mt-2 break-words leading-6 text-slate-500">{board.sample_job.message}</p>
     </details>}
    </div>
   </div>}
   {tab==='global'&&board.ranking_source?.available&&<div className="mt-4 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm text-slate-600">
    <ResultTime label="选品" captured={board.ranking_source.as_of}/>
    <span>来源快照 {board.ranking_source.total?.toLocaleString('zh-CN')} 件 · 符合价格与交付条件 {board.ranking_source.eligible?.toLocaleString('zh-CN')} 件 · {metricLabels[board.options.sort]}优先</span>
    <a href={board.ranking_source.source_url} target="_blank" rel="noreferrer" className="underline">数据来源</a>
   </div>}
   {tab==='global'&&board.jobs.find(j=>j.kind==='sitewide')&&<p className="mt-2 text-sm text-slate-600">最近定时选品 · {board.jobs.find(j=>j.kind==='sitewide')?.message||'等待完成'}</p>}
   {tab==='ranked'&&board.history_total!==undefined&&<>
    <SampleHistory refreshKey={String(board.sample_job?.id)+'/'+String(board.sample_job?.state)} read={post}/>
    {board.snapshot&&<button className={button+' mt-4'} aria-expanded={legacyOpen} onClick={()=>setLegacyOpen(!legacyOpen)}>旧版快照（{board.ranked.length} 件）</button>}
   </>}
   {tab==='ranked'&&showLegacy&&board.snapshot&&<SnapshotSummary snapshot={board.snapshot}
    nickname={accounts.find(account=>account.id===board.snapshot?.account)?.nickname}/>}
   {tab==='materials'&&board.heat_history?.directions?<MaterialBoard data={board.heat_history.directions} renderAction={item=>{
    const listing=board.listings.find(r=>r.item===item&&r.target===target),key=target+'/'+item;
    return <PublicationAction listing={listing} pending={publishing===key} disabled={!target||busy||!!publishing}
     error={publishError.key===key?publishError.text:undefined} onRefresh={()=>void load().catch(e=>setError(String(e)))}
     onSubmit={()=>void post('material_product',{item}).then(r=>publish(r.product as Product,listing,'rising')).catch(e=>setError(String(e)))}/>;
   }}/>:tab==='trials'?<TrialReport key={target} target={target} call={post}/>:tab==='ranked'&&!showLegacy?null:tab==='trends'?board.heat_history&&<HeatTrends read={post} history={board.heat_history} busy={busy||!!activeManual} onWatch={watchItem}
     onPrioritize={(item,replace)=>void perform(async()=>{await post('heat_prioritize',{item,replace})})}
     onEnable={enabled=>void perform(async()=>{await post('heat_enable',{enabled})})}
     onReview={()=>void perform(async()=>{await post('heat_review')})}/>:!shownProducts.length?<div className="py-9 text-center text-sm text-slate-500"><Search className="mx-auto mb-2" size={21}/>{tab==='imports'?'还没有导入商品':'暂无符合条件的虚拟商品热度记录'}</div>:
   <ul className="mt-3 divide-y">{pageProducts.map((p,index)=>{
    const listing=board.listings.find(x=>x.item===p.item_id&&x.target===target);
    const key=target+'/'+p.item_id;
    return <li key={p.item_id} className="flex flex-wrap items-center gap-3 py-3">{(tab==='global'||tab==='sample')&&<span className="min-w-5 text-sm font-semibold tabular-nums" aria-label={'第 '+((currentPage-1)*pageSize+index+1)+' 名'}>{(currentPage-1)*pageSize+index+1}</span>}{p.images[0]&&<img src={p.images[0]} loading="lazy" referrerPolicy="no-referrer" className="h-14 w-14 rounded object-cover" alt=""/>}
   <div className="min-w-40 flex-1"><a className="font-medium" href={p.url} target="_blank" rel="noreferrer">{p.title} <ExternalLink className="inline" size={13}/></a><p className="mt-1 text-sm text-slate-600">¥{p.price}　<a href={p.seller_url} target="_blank" rel="noreferrer">{p.seller||p.seller_url}</a></p>
   {tab!=='imports'&&<p className="mt-1 flex flex-wrap gap-x-4 text-sm tabular-nums text-slate-700">
    {(Object.keys(metricLabels) as Metric[]).map(k=><span key={k}>{metricLabels[k]} {p[k]==null?'—':p[k].toLocaleString('zh-CN')}</span>)}
   </p>}{tab!=='imports'&&p.file_evidence&&<p className="mt-1 text-xs text-slate-500">{p.category&&'闲鱼商品分类 · '+p.category+'　'}卖家描述含「{p.file_evidence}」</p>}{tab!=='imports'&&p.detail_checked_at&&<p className="mt-1 text-xs text-slate-500">{p.detail_reused?'复用核验':'核验时间'} {captureClock.format(new Date(p.detail_checked_at*1000))}</p>}</div>
   {board.heat_history&&p.file_evidence&&<button type="button" className={button}
     disabled={busy}
     onClick={()=>{
       const selected=!savedItems.has(p.item_id);
       if(tab==='global'&&selected)void perform(async()=>{await post('sitewide_product',{item:p.item_id});await post('heat_watch',{item:p.item_id,selected})});
       else watchItem(p.item_id,selected);
     }}>{savedItems.has(p.item_id)?'移出观察':board.heat_history.watched.length>=10?'保存候选':'加入观察'}</button>}
   <PublicationAction listing={listing} pending={publishing===key} disabled={!target||busy||Boolean(publishing)}
    error={publishError.key===key?publishError.text:undefined} onSubmit={()=>tab==='global'&&!listing?void post('sitewide_product',{item:p.item_id}).then(r=>publish(r.product as Product)).catch(cause=>setPublishError({key,text:String(cause)})):void publish(p,listing,tab==='ranked'&&board.options.sort==='want_count'&&board.snapshot?.sort==='want_count'?'wanted':undefined)}
    onRefresh={()=>void load().catch(cause=>setPublishError({key,text:String(cause)}))}/>
   {tab==='imports'&&<button type="button" className="rounded-lg px-3 py-2 text-sm text-red-700 hover:bg-red-50 disabled:opacity-50"
    disabled={busy||Boolean(publishing)} onClick={()=>{
     if(window.confirm('从分享导入列表删除「'+p.title+'」？'))
       void perform(async()=>{await post('delete_import',{item:p.item_id});setMessage('已删除导入记录')});
    }}>删除</button>}</li>})}</ul>}
   {listVisible&&productCount>0&&<nav aria-label="商品分页" className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4 text-sm text-slate-600">
    <span>共 {productCount} 件 · 每页 {pageSize} 件</span>
    <div className="flex items-center gap-3">
     <button type="button" className={button} disabled={busy||currentPage<=1} onClick={()=>{
      if(tab==='sample')void perform(async()=>{samplePage.current=currentPage-1});else setListPage(currentPage-1);
     }}>上一页</button>
     <span aria-live="polite" className="tabular-nums">第 {currentPage} / {totalPages} 页</span>
     <button type="button" className={button} disabled={busy||currentPage>=totalPages} onClick={()=>{
      if(tab==='sample')void perform(async()=>{samplePage.current=currentPage+1});else setListPage(currentPage+1);
     }}>下一页</button>
    </div>
   </nav>}</section>
  </>}</main>
}
