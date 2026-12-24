import {useCallback, useEffect, useRef, useState} from 'react';
import {CollectionDetails,type Diagnostics} from './SelectionInsights';
import SampleHistory from './SampleHistory';
import HeatTrends, {type HeatHistory} from './HeatTrends';
import {Clock, ChevronDown, Compass, ExternalLink, Search} from 'lucide-react';
import {contractClient,runContractRequest} from '../../../shared/api-contract/client';
import {getAccountDetails} from '../accounts/api';
import {getAccountOrder,sortAccounts} from '../../../shared/accounts/accountOrder';
import {getItemPublishBatch,previewItemPublishBatch,retryFailedItemPublishBatch,startItemPublishBatch} from '../items/api';

import {batchStatusText,canRetryBatch,isBatchInProgress} from '../items/batchState';

const metricLabels={want_count:'想要',collect_count:'收藏',browse_count:'浏览'} as const;
type Metric=keyof typeof metricLabels;
type Options={minimum:string;maximum:string;sort:Metric;weekdays:number[];at:string};
/** 商品快照的 collected_at 为固定首次入库秒数，detail_checked_at 为最新详情观测秒数。 */
type Product={
 item_id:string;title:string;description:string;price:string;images:string[];seller:string;seller_url:string;url:string;status:string;category?:string;file_evidence?:string;collected_at?:number|null;detail_checked_at?:number;detail_reused?:boolean} & Partial<Record<Metric,number|null>>;
type Schedule = {id:string; enabled:boolean; options:Options};
type ScheduleDraft = {id:string; isNew:boolean; options:Options};
type Job = {id:number;kind:string;state:string;message:string;created:number};
type Listing={item:string;target:string;batch:string;status?:string;row_status?:string;target_item?:string;error_message?:string;failure_kind?:string};

/** 发布关联须同时具有闲鱼商品 ID 和行级成功，兼容旧记录仅有批次完成状态。 */
function isPublished(listing?:Listing):boolean {
 return Boolean(listing?.target_item)&&(listing?.row_status==='success'||(!listing?.row_status&&listing?.status==='completed'));
}
/** 同一次成功采集的原始数量，随对应榜单持久保存。 */
type CollectionCounts={
 /** 首页已渲染商品按商品 ID 去重后的数量，单位为件。 */
 homepage:number;
 /** 本批计划读取的详情数。旧版初筛可能排除部分首页商品。 */
 candidates:number;
 /** 实际成功返回详情的商品数量，包含后续被筛掉的商品。 */
 details:number;
 /** 符合采集策略且具备排序指标的商品数量。 */
 ranked:number;
};
// 样本统计以当前用户实际见过的商品 ID 去重，旧记录的原始采集数量允许未知。
type SampleBoard={sort:Metric;minimum:string;maximum:string;total:number;checked:number;eligible:number;missing:number;captured?:number|null;collection_counts?:CollectionCounts|null;page?:number;page_size?:number;pages?:number;items:Product[]};
/** 选品页面快照包含后台当前任务，驱动串行任务提示与状态轮询。 */
type Board={
 /** 首页筛选和按采集账号汇总的近七日统计。 */
 diagnostics?:Diagnostics;
 /** 轮询只切换下一次任务的来源账号，商品数据按用户统一保存。 */
 account_policy?:{rotation:boolean;last_account:string};
 /** 独立的分享导入名额，覆盖最近五条任务之外仍在排队的导入。 */
 active_import?:Job|null;
 verification_hold?:boolean;history_total?:number;sample_hold?:string|null;sample_board?:SampleBoard;sample_job?:Job|null;active_job?:Job|null;options:Options;schedules:Schedule[];ranking_source:{available:boolean;reason:string;items?:Product[];total?:number;eligible?:number;missing?:number;as_of?:number;source_url?:string};jobs:Job[];active_manual:Job|null;
 pause?:{until:number;reason:string}|null;heat_history?:HeatHistory;ranked:Product[];imports:Product[];listings:Listing[]};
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

function ResultTime({label,captured,created}:{label:'选品'|'搜索'|'任务'|'采集';captured?:number;created?:number}){
 const seconds=captured??created;
 const date=new Date(typeof seconds==='number' && seconds>0?seconds*1000:NaN);
 return <span className="inline-flex flex-wrap items-baseline gap-x-2">
   <span className="text-slate-500">{label}{captured==null&&created!=null?'发起时间':'时间'}</span>
   {Number.isFinite(date.getTime())?<time dateTime={date.toISOString()} title="北京时间" className="whitespace-nowrap font-bold tabular-nums text-slate-900">{captureClock.format(date).replace(':','：')} 秒</time>:<span>—</span>}
 </span>;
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

/** 只有整批已结束且未拿到目标商品 ID 的失败行可从选品中移除。 */
function removableFailure(/* 当前目标账号绑定的发布记录。 */listing?:Listing):boolean {
 return listing?.status==='failed'&&listing.row_status==='failed'&&!listing.target_item;
}

/** 来源和目标共同锁定发布批次，刷新、重试和移除分别处理。 */
function PublicationAction({listing, disabled, pending, error, onSubmit, onRefresh, onRemove}:{
 /** 用户确认后仅移除共用选品列表中的这一件来源商品。 */
 onRemove:(/* 按服务器返回的来源、目标和批次再次验证。 */listing:Listing)=>void;
 /** 当前来源商品在所选目标账号的持久发布记录。 */
 listing?:Listing;
 /** 页面繁忙或目标账号缺失时禁用动作。 */
 disabled:boolean;
 /** 当前商品的发布请求是否仍在提交。 */
 pending:boolean;
 /** 当前商品最近一次提交或读取失败的提示。 */
 error?:string;
 /** 使用原批次继续发布或重试允许恢复的步骤。 */
 onSubmit:()=>void;
 /** 只读取已有发布记录，不创建新批次。 */
 onRefresh:()=>void;
}){
 // 行级失败决定是否显示失败原因及安全重试入口。
 const failed=listing?.row_status==='failed';
 // 运行中的批次保持等待，避免同一商品重复提交。
 const active=isBatchInProgress(listing?.status);
 // 行级成功及闲鱼商品 ID 确认已发布，兼容旧响应仅提供批次完成状态。
 const completed=isPublished(listing);
 // 仅确定失败且可恢复的步骤允许沿用原批次重试。
 const retry=failed&&!active&&!['uncertain_remote','validation','stock_permission_missing','copy_edit_unsupported'].includes(listing?.failure_kind||'');
 // 单行已成功时立即展示已发布，批次仍在处理其他步骤也不重复开放发布。
 const message=completed?'已发布':failed
   ? (listing?.target_item?'闲鱼已创建商品，本地处理失败':'发布失败')+' · '+(listing?.error_message||'请查看发布记录')
   : active?'正在发布…':listing?.status==='preview'?'等待提交':listing?(listing.status?'发布状态 · '+batchStatusText(listing.status):'暂时无法读取原批次状态'):'';
 // 已发布的来源商品在当前目标账号只展示状态和闲鱼链接。
 const canSubmit=!completed&&(!listing||listing.status==='preview'||retry);
 return <div className="flex min-w-0 max-w-full flex-col items-start gap-1.5 sm:max-w-xs sm:items-end">
   {message&&<span role="status" className={'break-words text-sm '+(failed?'text-red-700':completed?'text-emerald-700':'text-slate-600')}>{message}</span>}
   {error&&<span role="alert" className="text-sm text-red-700">{error}</span>}
   {listing?.target_item&&<a className="text-sm underline" href={'https://www.goofish.com/item?id='+encodeURIComponent(listing.target_item)} target="_blank" rel="noreferrer">查看闲鱼商品</a>}
   <div className="flex flex-wrap items-center gap-2">
   {canSubmit?<button className={button} disabled={disabled} onClick={onSubmit}>{pending?'正在提交…':retry?(listing?.target_item?'重试本地处理':'重试发布'):listing?'继续发布':'一键发布'}</button>
    :listing&&!completed&&!active&&<button className={button} disabled={disabled} onClick={onRefresh}>刷新状态</button>}
   {listing&&removableFailure(listing)&&<button type="button" disabled={disabled} className={button+' text-red-700'}
    onClick={/* 从当前行取得原批次，不读取切换账号后的新选择。 */()=>onRemove(listing)}>删除</button>}
   </div>
 </div>
}

/** 选品沿用商品和规则共用的选择，手动切换交回应用壳持久保存。 */
type SelectionProps={
 /** 当前用户跨页面保留的账号 ID，失效时回退自定义排序第一项。 */
 initialAccountId?:string;
 /** 将有效选择同步到商品列表、自动化规则和服务端设置。 */
 onAccountChange?:(/* account 是已加载归属列表中的账号。 */account:string)=>void;
};

/** Selection 统一展示多账号采集结果，任务使用提交时选择的账号或轮询策略。 */
export default function Selection({initialAccountId='',onAccountChange}:SelectionProps){
 const [board,setBoard]=useState<Board>(),[form,setForm]=useState<Options>();
 const [accounts,setAccounts]=useState<{id:string;nickname:string}[]>([]),[target,setTarget]=useState('');
 /** 分享文本与用户手动切换的结果页签，初始页由可用榜单决定。 */
 const [text,setText]=useState(''),[chosenTab,setTab]=useState<'sample'|'global'|'ranked'|'imports'|'trends'>();
 const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('');
 // 收起任务区时保留编辑中的排期，切换结果页签也不会丢失草稿。
 const [schedulesOpen,setSchedulesOpen]=useState(false);
 // 本地列表页码与服务端样本页码分别由当前列表和读取请求持有。
 const [listPage,setListPage]=useState(1);
 const samplePage=useRef(1);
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
   /** cancelled 保护账号加载在卸载和 StrictMode 重建时的旧响应。 */
   let cancelled=false;
   Promise.all([getAccountDetails(),getAccountOrder()]).then(([all,order])=>{
    if(cancelled)return;const sorted=sortAccounts(all,order);setAccounts(sorted.map(a=>({id:a.id,nickname:a.nickname||a.remark||a.id})));
   }).catch(/* cause 只更新仍在挂载的本次账号请求。 */cause=>{if(!cancelled)setError(String(cause))});
   load().catch(/* cause 属于当前页面的策略读取。 */cause=>{if(!cancelled)setError(String(cause))});
   return ()=>{cancelled=true;mounted.current=false};
 },[load]);
 useEffect(/* 账号列表完成后恢复共享选择，删除的账号回退自定义排序第一项。 */()=>{
   if(!accounts.length)return;
   /** selected 只允许属于当前用户的账号。 */
   const selected=accounts.some(/* account 是归属校验后的摘要。 */account=>account.id===initialAccountId)?initialAccountId:accounts[0].id;
   setTarget(selected);
   if(selected!==initialAccountId)onAccountChange?.(selected);
 },[accounts,initialAccountId,onAccountChange]);
 /** selectAccount 将采集和发布的手动选择同步给另外两个业务页面。 */
 function selectAccount(/* account 是下拉框选中的归属账号。 */account:string){
   setTarget(account);onAccountChange?.(account);
 }
 const watchItem=(item:string,selected:boolean)=>void perform(async()=>{await post('heat_watch',{item,selected})});
 const activeManual=board?.active_manual;
 // 所有在途任务都触发本地状态轮询，顶部明确指出占用的是采集还是复查。
 const activeJob=board?.active_job??activeManual??board?.jobs.find(job=>['queued','running'].includes(job.state));
 /** 已排队或正在读取的分享导入独占导入名额，采集与复查不占用此名额。 */
 const activeImport=board?.active_import??board?.jobs.find(/* 兼容旧版任务列表中的导入状态。 */job=>job.kind==='import'&&['queued','running'].includes(job.state));
 // 所有在途平台任务都占用同一串行队列。
 const working=Boolean(activeJob);
 /** 共享保护期以服务端时间为准，到期重新读取状态。 */
 const platformPaused=Boolean(board?.pause||board?.verification_hold);
 useEffect(/* 暂停到期自动刷新本地状态，恢复后续排期。 */()=>{
   if(!board?.pause)return;
   /** 页面离开时取消这次到期刷新。 */
   const timer=setTimeout(/* 仅刷新本地服务状态。 */()=>void load().catch(/* 下次手动操作仍会读取最新状态。 */()=>{}),Math.max(0,board.pause.until*1000-Date.now())+1000);
   return /* 清理该保护期的刷新计划。 */()=>clearTimeout(timer);
 },[board?.pause?.until,load]);
 // 记录数跨页签和分页保持一致，只统计具有当前排序指标的合格商品。
 const sampleCount=Math.max(0,(board?.sample_board?.eligible??0)-(board?.sample_board?.missing??0));
 // 任务名称解释采集暂不可用的原因，分享入口仍可打开粘贴框。
 const activeLabel=activeJob?.kind==='review_heat'?'正在复查历史商品…':activeJob?.kind==='import'?'正在解析分享…':'正在采集…';
 // 全站来源在当前策略下有上榜商品时才开放入口，刷新后空榜回到样本。
 const hasGlobalResults=Boolean(board?.ranking_source?.available&&board.ranking_source.items?.length);
 const tab=chosenTab&&chosenTab!=='global'?chosenTab:hasGlobalResults?'global':'sample';
 const shownProducts=tab==='sample'?board?.sample_board?.items??[]:tab==='global'?board?.ranking_source?.items??[]:tab==='imports'?board?.imports??[]:board?.ranked??[];
 // 样本沿用服务器的全局排名，其余已加载列表按当前页切片。
 const productCount=tab==='sample'?sampleCount:shownProducts.length;
 const totalPages=tab==='sample'?board?.sample_board?.pages??1:Math.max(1,Math.ceil(productCount/pageSize));
 const currentPage=tab==='sample'?board?.sample_board?.page??1:Math.min(listPage,totalPages);
 const pageProducts=tab==='sample'?shownProducts:shownProducts.slice((currentPage-1)*pageSize,currentPage*pageSize);
 const listVisible=tab!=='ranked'&&['sample','global','ranked','imports'].includes(tab);
 useEffect(/* 切换页签回到首页，导入时聚焦链接框，无异步资源。 */()=>{
   setListPage(1);
   if(tab==='imports')shareInput.current?.focus();
 },[tab]);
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
 /** 首次发布由当前入口传入全局序号，后续重试沿用已绑定的快照。 */
 async function publish(p:Product,listing:Listing|undefined,source:string,rank:number){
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
       const binding=await post('bind',{item:p.item_id,target,batch:preview.preview_id,source,rank});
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
 /** 二次确认后更新云端选品列表，刷新跨页签的数量和实测记录。 */
 function removeFailed(/* 操作使用点击时的发布关联，服务器复核最新状态。 */listing:Listing){
   if(busy||publishLock.current)return;
   if(!window.confirm('从所有账号共用的选品列表删除这件商品？将同时移出采集热度榜、历史采集、已导入、近期升温和重点观察。闲鱼商品和发布记录会保留。'))return;
   void perform(/* 仅提交本地选品操作，不调用闲鱼发布接口。 */async()=>{
     await post('remove_failed_product',{item:listing.item,target:listing.target,batch:listing.batch});
     setMessage('已从选品列表删除');
   });
 }
 /** 与每行的已发布标记复用同一判定，只统计当前目标账号。 */
 const publishedItems=new Set((board?.listings??[])
  .filter(/* 其他账号发布过的来源仍可在当前账号发布。 */listing=>listing.target===target&&isPublished(listing))
  .map(/* 以来源商品 ID 匹配历史和导入记录。 */listing=>listing.item));
 /** 观察列表净增相同时优先展示当前账号尚未发布的导入商品。 */
 const priorityItems=new Set((board?.imports??[])
  .filter(/* 排序和筛选使用相同的发布状态。 */product=>!publishedItems.has(product.item_id))
  .map(/* 优先级集合只保存来源商品 ID，供观察列表本地排序。 */product=>product.item_id));
 /** 历史与升温视图复用目标账号的发布关联，记录发布来源与排名。 */
 function savedPublication(item:string,source:string,rank:number){
   /** 同一来源在不同目标账号各自拥有独立发布批次。 */
   const listing=board?.listings.find(/* 当前关联同时匹配来源商品与目标账号。 */row=>row.item===item&&row.target===target);
   /** 提交状态和错误提示按目标账号及来源商品隔离。 */
   const key=target+'/'+item;
   return <PublicationAction onRemove={removeFailed} listing={listing} pending={publishing===key} disabled={!target||busy||!!publishing}
    error={publishError.key===key?publishError.text:undefined}
    onRefresh={/* 刷新已有批次的状态，失败只显示在当前商品。 */()=>void load().catch(/* 当前商品发布状态读取失败的原因。 */cause=>setPublishError({key,text:String(cause)}))}
    onSubmit={/* 从本地已保存详情取得发布字段，沿用原批次与重试流程。 */()=>void post('material_product',{item}).then(/* 当前商品详情用于本次目标账号的发布。 */result=>publish(result.product as Product,listing,source,rank)).catch(/* 详情读取失败只影响当前商品。 */cause=>setPublishError({key,text:String(cause)}))}/>;
 }
 /** 归档列表沿用现有观察和发布操作。 */
 function savedActions(item:string,source:string,rank:number){
  /** 是否已在统一观察名单中。 */
  const watched=board?.heat_history?.watched.includes(item);
  return <div className="flex flex-wrap items-center gap-3">
   {board?.heat_history&&<button type="button" className={watched?button.replace('text-slate-700','text-red-400'):button} disabled={busy}
     onClick={/* 只切换该商品的观察关系。 */()=>watchItem(item,!watched)}>{watched?'移出观察':'加入观察'}</button>}
   {savedPublication(item,source,rank)}
  </div>;
 }
 return <main className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
  <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
   <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
    <h1 className="flex items-center gap-2 text-2xl font-semibold text-slate-900"><Compass size={25}/>选品推荐</h1>
    <label className="flex items-center gap-2 text-sm text-slate-500">采集账号<select className="h-10 w-36 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900" value={target} disabled={!accounts.length} onChange={/* 手动选择成为三页共用的当前账号。 */event=>selectAccount(event.target.value)}>{accounts.map(/* 选项顺序遵循账号管理的自定义排序。 */account=><option key={account.id} value={account.id}>{account.nickname}</option>)}</select></label>
   </div>
   <div className="flex flex-wrap items-center gap-2">
    <button type="button" className={primary+' h-10'} disabled={!board} onClick={()=>{setTab('imports');shareInput.current?.focus()}}>分享导入</button>
    <button type="button" className={button+' h-10'} disabled={!form||!target||busy||working||platformPaused} onClick={()=>void perform(async()=>{
     await post('sample',{options:form!,account:target});samplePage.current=1;setTab('sample');setMessage('采集任务已提交');
    })}>{working?activeLabel:'立即采集'}</button>
   </div>
  </header>
  {error&&<p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-800">{error}</p>}
  {message&&<p role="status" className="rounded-xl bg-emerald-50 p-3 text-sm text-emerald-800">{message}</p>}
  {activeJob&&<p role="status" className="rounded-xl bg-slate-50 p-3 text-sm text-slate-700">{activeLabel}　<strong>{captureClock.format(activeJob.created*1000)}</strong>　{activeJob.state==='queued'?'排队中':activeJob.message||'正在读取闲鱼数据'}</p>}
  {!form||!board?<p>{error?'选品数据暂不可用':'正在读取选品策略…'}</p>:<>
  <section className={panel} aria-label="选品策略">
   <div className="mb-3 flex items-center justify-between gap-3">
    <h2 className="font-semibold">选品策略</h2>

   </div>
   <div className="flex flex-wrap items-end gap-3 sm:gap-4">
    <StrategyFields form={form} onChange={setForm} />
    <label className="text-sm text-slate-600">采集方式<select className={strategyField+' sm:w-44'} value={board.account_policy?.rotation===false?'fixed':'rotation'} disabled={busy} onChange={/* 模式保存在当前用户配置中，定时与手动采集共同使用。 */event=>{
     /** rotation 固定本次事件值，异步刷新期间不再读取 DOM。 */
     const rotation=event.target.value==='rotation';
     void perform(/* 模式切换成功后重新读取服务端状态。 */async()=>{await post('account_rotation',{rotation})});
    }}><option value="rotation">按账号顺序轮询</option><option value="fixed">当前账号采集</option></select></label>
    <button className={button+' h-10 shrink-0'} disabled={busy} onClick={()=>perform(async()=>{await post('save_defaults',{options:form});setMessage('默认策略已保存')})}>保存默认策略</button>
   </div>
   {board.account_policy?.rotation!==false&&<p className="mt-3 text-sm text-slate-500">从所选账号开始，后续每次采集按账号管理顺序轮换一个账号。所有账号采集的商品合并去重。</p>}
   {board.sample_hold&&!board.pause&&!board.verification_hold&&<p role="status" className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">定时采集已暂停。确认账号可正常访问闲鱼后，可点击立即采集恢复。</p>}
   {board.pause&&<p role="status" className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">{board.pause.reason}，暂停至 {captureClock.format(new Date(board.pause.until*1000))}，到期自动刷新并恢复后续排期。</p>}

  </section>
  <section className={panel}><div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-slate-200">
   <div className="-mb-px flex flex-wrap items-center gap-x-5">
    {tab==='sample'&&!hasGlobalResults
     ?<h2 className="flex min-h-12 items-center gap-1.5 font-semibold text-slate-900">采集热度榜 {sampleCount}</h2>
     :<button type="button" aria-pressed={tab==='sample'} className={resultTab} onClick={()=>setTab('sample')}>采集热度榜 {sampleCount}</button>}
    {hasGlobalResults&&<button type="button" aria-pressed={tab==='global'} className={resultTab} onClick={()=>setTab('global')}>全站网盘发货热榜</button>}
    {(['ranked','imports'] as const).map(k=><button key={k} aria-pressed={tab===k} className={resultTab} onClick={()=>setTab(k)}>{k==='ranked'?'历史采集':'已导入'} {k==='ranked'?board.history_total??board.ranked.length:board[k].length}</button>)}
    {board.heat_history&&<button type="button" aria-pressed={tab==='trends'} className={resultTab} onClick={()=>setTab('trends')}>近期升温</button>}
   </div>
   {(shownProducts.length>0||(tab!=='global'&&tab!=='sample'))&&<label className="mb-2 flex shrink-0 items-center gap-2 text-sm text-slate-500">发布到 <select className="h-10 w-36 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900" value={target} onChange={/* 各商品视图共用当前发布目标账号。 */event=>selectAccount(event.target.value)}>{accounts.map(/* 仅展示当前用户有权管理的账号。 */account=><option key={account.id} value={account.id}>{account.nickname}</option>)}</select></label>}</div>
   {tab==='imports'&&<form className="mt-4 flex flex-wrap items-center gap-2" onSubmit={event=>{
     // 回车和按钮共用导入名额，采集或复查期间允许先提交到串行队列。
     event.preventDefault();
     if(busy||activeImport||platformPaused||!text.trim())return;
     void perform(/* 导入入队后清空已提交文本，结果通过本地状态轮询更新。 */async()=>{await post('import',{text,account:target});setText('');setMessage('分享导入已提交，当前任务完成后优先解析')});
   }}>
    <label htmlFor="selection-share" className="sr-only">闲鱼商品链接或分享文本</label>
    <input ref={shareInput} id="selection-share" className="h-10 min-w-0 flex-1 rounded-lg border border-slate-300 px-3 text-sm" value={text} onChange={event=>setText(event.target.value)} placeholder="粘贴闲鱼商品链接或分享文本"/>
    <button type="submit" className={button+' h-10 shrink-0'} disabled={busy||!!activeImport||platformPaused||!text.trim()}>解析商品</button>
   </form>}
   {tab==='imports'&&activeImport?.state==='queued'&&<p role="status" className="mt-3 text-sm text-slate-600">分享导入已排队，当前任务完成后优先解析。</p>}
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
    <div className="flex items-baseline gap-2"><h2 className="font-semibold">定时任务</h2><span className="text-xs text-slate-500">北京时间 · 商品复查每天另执行 4 次</span></div>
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
    <p aria-label="本次采集数量" className="flex flex-wrap items-center gap-x-2 gap-y-1">
     <span>多来源获取 <strong className="font-semibold text-slate-900">{board.sample_board.collection_counts?.homepage??'—'} 件</strong></span>
     <span aria-hidden="true" className="text-slate-400">→</span>
     {board.sample_board.collection_counts&&board.sample_board.collection_counts.homepage>board.sample_board.collection_counts.candidates&&<>
      {board.diagnostics?.last?<><span>已归档或导入 <strong>{board.diagnostics.last.archived} 件</strong></span>
       <span>近期已筛除 <strong>{board.diagnostics.last.recent} 件</strong></span></>:<span>旧版初筛跳过 <strong className="font-semibold text-slate-900">{board.sample_board.collection_counts.homepage-board.sample_board.collection_counts.candidates} 件</strong></span>}
      <span aria-hidden="true" className="text-slate-400">→</span>
     </>}
     <span>已筛选详情 <strong className="font-semibold text-slate-900">{board.sample_board.collection_counts?.details??'—'} 件</strong></span>
     <span aria-hidden="true" className="text-slate-400">→</span>
     <span>新增入榜 <strong className="font-semibold text-slate-900">{board.sample_board.collection_counts?.ranked??'—'} 件</strong></span>
     {!!board.sample_board.collection_counts&&board.sample_board.collection_counts.candidates>board.sample_board.collection_counts.details&&<span className="text-amber-700">详情未获取 <strong className="font-semibold">{board.sample_board.collection_counts.candidates-board.sample_board.collection_counts.details} 件</strong></span>}
    </p>
    <span className="text-slate-500">{board.sample_board.minimum||'0'}～{board.sample_board.maximum||'不限'} 元 · {metricLabels[board.sample_board.sort]}优先</span>
    </div>
    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 border-t border-slate-200/70 pt-3">
     {board.sample_board.captured&&<ResultTime label="采集" captured={board.sample_board.captured}/>}
     {board.sample_job&&<details className="group w-full sm:w-auto sm:max-w-[55%]">
      <summary className="flex cursor-pointer list-none items-center gap-2 text-slate-600 hover:text-slate-900 sm:justify-end [&::-webkit-details-marker]:hidden">
       <span role="status">本次采集 · {states[board.sample_job.state]}</span><ChevronDown size={14} aria-hidden="true" className="shrink-0 transition-transform group-open:rotate-180"/>
      </summary>
      <p className="mt-2 break-words leading-6 text-slate-500">{board.sample_job.message}</p>
     </details>}
    </div>
    {board.diagnostics&&<CollectionDetails data={board.diagnostics} accounts={accounts}/>}
   </div>}
   {tab==='global'&&board.ranking_source?.available&&<div className="mt-4 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm text-slate-600">
    <ResultTime label="选品" captured={board.ranking_source.as_of}/>
    <span>来源快照 {board.ranking_source.total?.toLocaleString('zh-CN')} 件 · 符合价格与交付条件 {board.ranking_source.eligible?.toLocaleString('zh-CN')} 件 · {metricLabels[board.options.sort]}优先</span>
    <a href={board.ranking_source.source_url} target="_blank" rel="noreferrer" className="underline">数据来源</a>
   </div>}
   {tab==='global'&&board.jobs.find(j=>j.kind==='sitewide')&&<p className="mt-2 text-sm text-slate-600">最近定时选品 · {board.jobs.find(j=>j.kind==='sitewide')?.message||'等待完成'}</p>}
   {tab==='ranked'?<SampleHistory refreshKey={[
    board.history_total,board.sample_job?.id,board.sample_job?.state,board.heat_history?.review?.created,
    board.heat_history?.review?.state,board.heat_history?.review?.message,
   ].join('/')} read={post}
     renderAction={/* 当前页的全局序号。 */(item,rank)=>savedActions(item,'history',rank)}/>:
    tab==='trends'?board.heat_history&&<HeatTrends history={board.heat_history} priorityItems={priorityItems} publishedItems={publishedItems} busy={busy} reviewBusy={!!activeManual} onWatch={watchItem}
     renderAction={/* 记录当前升温视图中的排名。 */(item,rank)=>savedPublication(item,'trends',rank)}
     readPaused={platformPaused} onPause={/* 暂停当前复查，结果由后台保存并通过轮询更新。 */()=>void perform(/* 短请求状态保护暂停提交。 */async()=>{await post('heat_pause')})}
     onReview={/* 提交新的复查任务，后续由页面轮询跟踪。 */()=>void perform(/* 仅等待任务入队，不占用后台任务状态。 */async()=>{await post('heat_review',{account:target})})}/>:!shownProducts.length?<div className="py-9 text-center text-sm text-slate-500"><Search className="mx-auto mb-2" size={21}/>{tab==='imports'?'还没有导入商品':'暂无符合条件的虚拟商品热度记录'}</div>:
   <ul className="mt-3 divide-y">{pageProducts.map((p,index)=>{
    /** 发布时采用页面展示的跨页排名。 */
    const rank=(currentPage-1)*pageSize+index+1;
    const listing=board.listings.find(x=>x.item===p.item_id&&x.target===target);
    const key=target+'/'+p.item_id;
    return <li key={p.item_id} className="flex flex-wrap items-center gap-3 py-3"><span className="min-w-5 text-sm font-semibold tabular-nums" aria-label={'第 '+((currentPage-1)*pageSize+index+1)+' 条'}>{(currentPage-1)*pageSize+index+1}</span>{p.images[0]&&<img src={p.images[0]} loading="lazy" referrerPolicy="no-referrer" className="h-14 w-14 rounded object-cover" alt=""/>}
   <div className="min-w-40 flex-1"><a className="font-medium" href={p.url} target="_blank" rel="noreferrer">{p.title} <ExternalLink className="inline" size={13}/></a><p className="mt-1 text-sm text-slate-600">¥{p.price}　<a href={p.seller_url} target="_blank" rel="noreferrer">{p.seller||p.seller_url}</a></p>
   <p className="mt-1 flex flex-wrap gap-x-4 text-sm tabular-nums text-slate-700">
    {(Object.keys(metricLabels) as Metric[]).map(k=><span key={k}>{metricLabels[k]} {p[k]==null?'—':p[k].toLocaleString('zh-CN')}</span>)}
   </p>
   {tab!=='imports'&&p.file_evidence&&<p className="mt-1 text-xs text-slate-500">{p.category&&'闲鱼商品分类 · '+p.category+'　'}卖家描述含「{p.file_evidence}」</p>}<p className="mt-1 text-xs text-slate-500">采集时间 <strong className="text-slate-800">{p.collected_at?captureClock.format(p.collected_at*1000):'—'}</strong></p></div>
   {board.heat_history&&(p.file_evidence||tab==='imports')&&<button type="button" className={board.heat_history.watched.includes(p.item_id)?button.replace('text-slate-700','text-red-400'):button}
     disabled={busy}
     onClick={()=>{
       const selected=!board.heat_history?.watched.includes(p.item_id);
       if(tab==='global'&&selected)void perform(async()=>{await post('sitewide_product',{item:p.item_id});await post('heat_watch',{item:p.item_id,selected})});
       else watchItem(p.item_id,selected);
     }}>{board.heat_history.watched.includes(p.item_id)?'移出观察':'加入观察'}</button>}
   <PublicationAction onRemove={removeFailed} listing={listing} pending={publishing===key} disabled={!target||busy||Boolean(publishing)}
    error={publishError.key===key?publishError.text:undefined} onSubmit={()=>tab==='global'&&!listing?void post('sitewide_product',{item:p.item_id}).then(r=>publish(r.product as Product,listing,'global',rank)).catch(cause=>setPublishError({key,text:String(cause)})):void publish(p,listing,tab,rank)}
    onRefresh={()=>void load().catch(cause=>setPublishError({key,text:String(cause)}))}/>
   {tab==='imports'&&!removableFailure(listing)&&<button type="button" className="rounded-lg px-3 py-2 text-sm text-red-700 hover:bg-red-50 disabled:opacity-50"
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
