import {useState,type ReactNode} from 'react';
import {ExternalLink} from 'lucide-react';
import GrowthScoreLine,{type GrowthScore,type GrowthEvidence} from './GrowthScore';

/** 指标顺序与想要、收藏、浏览的业务优先级一致。 */
const labels = {want_count:'想要', collect_count:'收藏', browse_count:'浏览'} as const;
type Metric = keyof typeof labels;
type Change = {
 /** 两次真实观测之间的指标净增。 */
 delta:number;
 /** 基线观测的 Unix 秒。 */
 from:number;
 /** 最近观测的 Unix 秒。 */
 to:number;
};
type Row = {
 /** 闲鱼商品 ID，也是观察关系的主键。 */
 item:string;
 /** 最近保存的商品标题。 */
 title:string;
 /** 卖家展示名。 */
 seller?:string;
 /** 已保存的人民币价格。 */
 price?:string;
 /** 现有缓存中的商品主图。 */
 images?:string[];
 /** 商品详情链接，旧记录可按 ID 构造。 */
 url?:string;
 /** 已保存的卖家主页。 */
 seller_url?:string;
 /** 卖家描述中的交付线索。 */
 file_evidence?:string;
 /** 平台商品类目。 */
 category?:string;
 /** 最近实际观测的 Unix 秒，尚无观测时为空。 */
 at:number|null;
 /** 首次入库的 Unix 秒，旧数据无法追溯时为空，复查不会改变。 */
 collected_at?:number|null;
 /** 当前保留的真实观测数量。 */
 samples:number;
 /** 最近核验商品是否可用。 */
 available:boolean;
 /** 最近观测的累计指标，缺失值保留为空。 */
 counts:Partial<Record<Metric,number|null>>;
 /** 当前窗口内具备真实基线的指标变化。 */
 change:Partial<Record<Metric,Change>>;
 /** 同类目中有真实增长的卖家数。 */
 rising_sellers:number;
};
/** 服务端快照、复查覆盖率与用户观察关系。 */
export type HeatHistory = {
 /** 定时复查是否启用。 */
 enabled:boolean;
 /** 已加入重点观察的商品 ID。 */
 watched:string[];
 /** 当前实例允许的重点观察数量。 */
 watch_limit?:number;
 /** 下次复查可处理的历史商品数。 */
 review_count?:number;
 /** 等待后续提交、补齐指标或重新读取的商品数。 */
 pending?:number;
 /** 每件商品的上次批次提交结果及最后有效读数时间，单位为秒。 */
 progress?:Record<string,{
  /** 服务端记录的待处理、缺失、部分有效和完整四种结果。 */
  result:'pending'|'missing'|'partial'|'complete';
  /** 最近一次完成批次请求的时间。 */
  attempted:number|null;
  /** 取得真实指标的最近时间。 */
  recorded:number|null;
 }>;
 /** 各窗口合格历史记录与分享导入商品去重后的排序 ID，共用 windows 中的快照。 */
 history_ids?:Record<string,string[]>;
 /** 各窗口正增长商品的选品评分，按商品 ID 查找。 */
 growth_scores?:Record<string,Record<string,GrowthScore>>;
 /** 各窗口共享的卖家和店铺成交汇总。 */
 growth_evidence?:Record<string,GrowthEvidence>;
 /** 入库累计变化按主指标排序，标题和图片复用日窗口的同一商品。 */
 entry_rows?:Array<Pick<Row,'item'|'change'> & Partial<Pick<Row,'at'|'counts'>>>;
 /** 大列表复用日窗口的商品资料，按各时间段独立的顺序和实测净增显示。 */
 window_rows?:Record<string,Array<Pick<Row,'item'|'change'> & Partial<Row>>>;
 /** 旧服务仅返回正增长记录。 */
 rising_windows?:Record<string,Row[]>;
 /** 各窗口的展示总数、可比较数和正增长数。 */
 window_counts?:Record<string,{
  /** 符合采集策略的历史商品与主动导入商品的去重总数。 */
  total:number;
  /** 具备当前指标真实比较基线的商品数。 */
  comparable:number;
  /** 当前指标净增为正的商品数。 */
  rising:number
 }>;
 /** 当前策略使用的排名指标。 */
 metric?:Metric;
 /** 所有历史商品在各时间窗口的观测。 */
 windows:Record<string,Row[]>;
 /** 最近一次复查任务的状态。 */
 review?:{
  /** 队列中的任务阶段。 */
  state:string;
  /** 服务端报告的复查进度或完成原因。 */
  message:string;
  /** 本次任务入队的 Unix 时间。 */
  created:number;
  /** 当前任务已收到暂停请求，等待当前批次结果保存。 */
  pause_requested?:boolean|number;
 }
};
type Props = {
 /** 服务端已加载的完整历史观测。 */
 history:HeatHistory;
 /** 已导入且未在当前目标账号确认发布的来源商品 ID，仅在观察视图净增相同时优先。 */
 priorityItems?:ReadonlySet<string>;
 /** 当前发布目标账号下已确认发布的来源商品 ID。 */
 publishedItems?:ReadonlySet<string>;
 /** 平台验证暂停期间禁用复查请求。 */
 readPaused?:boolean;
 /** 当前是否有未完成的页面操作。 */
 busy:boolean;
 /** 其他读取任务在途时阻止重复提交复查，当前复查仍可暂停。 */
 reviewBusy?:boolean;
 /** 用商品 ID 和目标观察状态更新观察关系。 */
 onWatch:(item:string,selected:boolean)=>void;
 /** 暂停当前用户已提交的复查，已读取结果保存后停止后续批次。 */
 onPause:()=>void;
 /** 提交一次历史复查任务。 */
 onReview:()=>void;
 /** 按来源商品 ID 渲染当前目标账号的发布状态与操作。 */
 renderAction?:(item:string,rank:number)=>ReactNode;
};
/** 窗口、观察操作和分页使用相同的轻量按钮样式。 */
const control='rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 disabled:opacity-50';
/** 所有实际采集时间按北京时间显示到秒。 */
const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
/** 本地分页仅切片已有快照，不触发闲鱼请求。 */
const pageSize=10;

/** 三项指标按统一顺序展示，同一对读数只显示一次时间。 */
const metrics=Object.keys(labels) as Metric[];

/** 将同一商品各项净增按实际起止秒分组，缺失基线的指标不参与分组。 */
function comparisonPeriods(/* 当前所选窗口内各指标的净增与时间。 */changes:Row['change']){
 /** 每组保留两个时间和共用这组读数的指标名。 */
 const periods: Array<Pick<Change,'from'|'to'> & {
  /** 起止时间相同的指标，按展示顺序排列。 */
  names:string[];
 }> = [];
 for(const key /* 按想要、收藏和浏览的显示顺序取指标。 */ of metrics){
  /** 起止时间来自计算该项净增时使用的快照。 */
  const change=changes[key];
  if(!change||change.to<=change.from)continue;
  /** 部分读数缺失时，不同指标可能从不同时间起算。 */
  const group=periods.find(/* 两端都一致才可以合并时间。 */p=>p.from===change.from&&p.to===change.to);
  if(group)group.names.push(labels[key]);
  else periods.push({from:change.from,to:change.to,names:[labels[key]]});
 }
 return periods;
}

/** 固定窗口沿用总小时数，入库跨度较长时按整天和余下时分秒展示。 */
function comparisonDuration(/* 两次实际观测相隔的秒数。 */seconds:number,/* 累计窗口单独显示完整天数。 */sinceEntry:boolean):string{
 /** 小时与分钟均取完整单位，剩余秒数单独展示。 */
 const hours=Math.floor(seconds/3600);
 /** 扣除完整小时后的整分钟。 */
 const minutes=Math.floor(seconds%3600/60);
 /** 省去零值单位，避免把整小时显示为多段。 */
 const parts:string[]=[];
 /** 固定窗口不拆分整天，便于直接与所选小时数对照。 */
 const days=sinceEntry?Math.floor(hours/24):0;
 if(days)parts.push(days+' 天');
 if(hours-days*24)parts.push((hours-days*24)+' 小时');
 if(minutes)parts.push(minutes+' 分钟');
 if(seconds%60)parts.push(seconds%60+' 秒');
 return parts.join(' ');
}

/** 默认展示合格历史商品和全部手动导入商品，观察视图展示全部已观察商品。 */
export default function HeatTrends({history,priorityItems,publishedItems,busy,reviewBusy,readPaused,onWatch,onPause,onReview,renderAction}:Props){
 /** 窗口、观察筛选和页码由用户操作拥有，切换条件后回到第一页。 */
 const [days,setDays]=useState('1');
 /** 观察开关在历史及导入记录和完整观察名单之间切换。 */
 const [onlyWatched,setOnlyWatched]=useState(false);
 /** 未发布筛选独立于时间窗口和重点观察。 */
 const [onlyUnpublished,setOnlyUnpublished]=useState(false);
 /** 页码仅用于本地已加载记录。 */
 const [page,setPage]=useState(1);
 /** 旧服务缺少升温结果字段时，也只接受所选指标真实净增为正的快照。 */
 const metric=history.metric??'want_count';
 /** 只有固定窗口才检查时长上限和短期标签。 */
 const sinceEntry=days==='entry';
 /** 兼容旧版完整窗口。新格式的顺序及变化来自所选窗口，商品信息按 ID 补齐。 */
 const sharedRows=sinceEntry?history.entry_rows??[]:history.window_rows?.[days];
 /** 共享窗口和入库累计均从日窗口读取商品信息。 */
 const baseRows=history.windows[sharedRows?'1':days]??[];
 /** 按来源 ID 合并，防止排序不同导致读数套到另一件商品上。 */
 const baseById=new Map(baseRows.map(/* 固定窗口的商品详情。 */row=>[row.item,row]));
 /** 旧服务尚未提供累计变化时，绝不把近一天的净增显示在累计窗口。 */
 const allRows=sharedRows?sharedRows.flatMap(/* 所选时段的实际起止时间和净增。 */entry=>{
  /** 来自同一次响应的基础快照。 */
  const base=baseById.get(entry.item);
  return base?[{...base,...entry}]:[];
 }):baseRows;
 /** 优先使用服务端合格升温结果，兼容旧服务的真实净增字段。 */
 const byId=sharedRows?new Map(allRows.map(/* 排序 ID 对应本窗口的真实变化。 */row=>[row.item,row])):baseById;
 /** 优先使用完整历史排序，旧服务仍按其可用范围显示。 */
 const historical=history.history_ids?.[days]?.flatMap(/* 跳过已不在当前快照中的商品。 */id=>byId.get(id)??[])??history.rising_windows?.[days]??allRows.filter(/* 本地快照只接受真实正增长。 */row=>(row.change[metric]?.delta??0)>0);
 /** 排名和展示共用同一基线校验，排除跨窗口或早于入库的变化。 */
 function measured(/* 当前商品及其有效入库时间。 */row:Row,/* 要比较的指标。 */key:Metric){
  /** 仅使用两次观测的实际差值，短跨度不做折算。 */
  const value=row.change[key];
  if(!value||value.to<=value.from||!Number.isFinite(value.delta))return;
  if(sinceEntry?!row.collected_at||value.from<row.collected_at:value.to-value.from>Number(days)*86400+7200)return;
  return value;
 }
 /** 观察列表在分页前按所选指标的实测净增降序排列，缺少可比读数的排在负增长之后。 */
 const candidates=onlyWatched?allRows
  .filter(/* 仅保留已观察的商品，同时取得独立数组。 */row=>history.watched.includes(row.item))
  .sort(/* 仅在净增相同时优先展示当前账号尚未发布的导入商品。 */(left,right)=>{
   /** 缺失值不能当作零增长。 */
   const a=measured(left,metric)?.delta,b=measured(right,metric)?.delta;
   if(a!==b)return a==null?1:b==null?-1:b-a;
   return Number(priorityItems?.has(right.item)??false)-Number(priorityItems?.has(left.item)??false);
  }):historical;
 /** 重点观察、收藏和浏览沿用净增排序，旧版快照不显示评分。 */
 const scores=!onlyWatched&&metric==='want_count'?history.growth_scores?.[days]:undefined;
 /** 先按目标账号过滤，再计算覆盖数和分页，保留原有排序。 */
 const rows=onlyUnpublished?candidates.filter(/* 仅排除已确认成功的商品。 */row=>!publishedItems?.has(row.item)):candidates;
 /** 数据刷新缩短末页时派生安全页码，不增加额外请求。 */
 const pages=Math.max(1,Math.ceil(rows.length/pageSize));
 /** 结果减少时安全落在当前末页。 */
 const currentPage=Math.min(page,pages);
 /** 当前页不改变全局排序与总记录数。 */
 const pageRows=rows.slice((currentPage-1)*pageSize,currentPage*pageSize);
 /** 服务端统计说明有多少合格商品具备当前窗口的真实基线。 */
 const coverage=onlyUnpublished?{
  total:rows.length,
  comparable:rows.filter(/* 仅统计有对应基线的商品。 */row=>row.change[metric]!=null).length,
  rising:rows.filter(/* 与服务端的升温统计使用相同的主指标。 */row=>(row.change[metric]?.delta??0)>0).length,
 }:history.window_counts?.[days];
 /** 最近复查任务独立于当前查看窗口。 */
 const review=history.review;
 /** 只有排队或运行中的复查允许暂停，同时阻止重复提交。 */
 const running=review&&['queued','running'].includes(review.state);
 return <div className="mt-4 space-y-4 border-t border-slate-200 pt-4">
  <div className="flex flex-wrap items-center justify-between gap-3">
   <div className="flex flex-wrap gap-2" aria-label="增量对比时间">
    {/* 窗口键和文案共同确定比较区间，切换只更新本地视图。 */}
    {Object.entries({'1':'近 24 小时','3':'近 3 天','7':'近 7 天',...(history.entry_rows?{entry:'入库至今'}:{})}).map(/* 窗口键绑定对应的时间文案。 */([key,label])=><button key={key} type="button" aria-pressed={days===key}
     className={control+(days===key?' border-slate-700 font-semibold':'')} onClick={/* 切换窗口后回到第一页。 */()=>{setDays(key);setPage(1)}}>{label}</button>)}
   </div>
   <div className="flex flex-wrap items-center gap-4">
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyUnpublished} onChange={/* 筛选后从第一页查看。 */event=>{setOnlyUnpublished(event.target.checked);setPage(1)}}/>仅看未发布</label>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyWatched} onChange={/* 切换观察条件后回到第一页。 */event=>{setOnlyWatched(event.target.checked);setPage(1)}}/>仅看重点观察 <span className="tabular-nums text-slate-500">{history.watched.length}/{history.watch_limit??20}</span></label>
   </div>
  </div>
  <div className="flex flex-wrap items-center gap-3 text-sm text-slate-600">
   <span>手动复查全部历史采集和已导入商品，不限价格。每批 5 件，逐条间隔 3 秒。定时复查跳过近 6 小时指标齐全的商品 · {history.enabled?'每天 09:00、12:00、15:00、18:00（北京时间）':'已暂停'}</span>
   <button type="button" className={control} disabled={busy||!running||!!review?.pause_requested} onClick={onPause}>{running&&review?.pause_requested?'正在暂停…':'暂停复查'}</button>
   <button type="button" className={control} disabled={busy||reviewBusy||readPaused||!!running||!(history.review_count??history.watched.length)} onClick={onReview}>{running?'复查进行中…':'复查一次'}</button>
  </div>
  {running&&!!review?.pause_requested&&<p className="text-xs text-slate-500">当前批次结果保存后暂停后续读取。</p>}
  {!!history.pending&&<p className="text-xs text-amber-700">{running?'待处理':'下次优先补查'} {history.pending} 件{!onlyWatched&&!sinceEntry&&' · 完整跨度优先，短期变化单独排序'}</p>}
  {review&&<p className="text-xs text-slate-600" role="status">最近复查提交时间　<strong>{clock.format(review.created*1000)}</strong>　{review.message||(running?'已入队或正在核验':'已完成')}</p>}
  {onlyWatched?<p className="text-xs text-slate-500">重点观察{onlyUnpublished?'中未发布':''}共 {rows.length} 件，按{labels[metric]}净增从高到低排列，暂无可比数据的排在最后。</p>:
   coverage&&<p className="text-xs text-slate-500">历史采集与已导入{onlyUnpublished?'中未发布':''}共 {coverage.total} 件，具备本窗口可比数据 {coverage.comparable} 件，升温 {coverage.rising} 件。{sinceEntry?'净增从入库后各项首次有效读数算到最近一次读数。':'净增按下方对比起点和终点计算。'}{scores&&'仅对想要净增为正的商品评分。'}</p>}
  {!rows.length?<p className="py-5 text-sm text-slate-500">{onlyUnpublished?'当前筛选条件下暂无未发布商品。':onlyWatched?'暂无重点观察商品。':'暂无符合采集条件的历史商品或已导入商品。'}</p>:
   <ul className="mt-3 divide-y">{/* 每页保留当前视图的排序，序号在分页间连续。 */}{pageRows.map(/* 商品和页内下标共同确定行内容与序号。 */(row,index)=>{
    /** 当前商品的观察关系由完整服务端快照派生。 */
    const watched=history.watched.includes(row.item);
    /** 实际对比区间只依赖商品读数，后续任务排队时仍显示原区间。 */
    const changes:Row['change']={};
    for(const key /* 分别验证每项的两个实际读数。 */ of metrics){
     /** 与排序使用同一有效区间。 */
     const value=measured(row,key);
     if(value)changes[key]=value;
    }
    /** 筛选、分页与切换窗口都不能串用其他商品的评分。 */
    const score=scores?.[row.item];
    /** 各指标共用或单独展示对比时间。 */
    const periods=comparisonPeriods(changes);
    /** 没有可比区间时也可展示最近取得指标的时间。 */
    const result=history.progress?.[row.item];
    /** 只有确实取得过读数时才使用商品快照时间，旧版数据回退到有效复查时间。 */
    const latest=row.samples>0||(sinceEntry&&row.at!=null)?row.at:result?.recorded;
    return <li key={row.item} className="flex flex-wrap items-center gap-3 py-3">
     <span className="min-w-5 text-sm font-semibold tabular-nums" aria-label={'第 '+((currentPage-1)*pageSize+index+1)+' 条'}>{(currentPage-1)*pageSize+index+1}</span>
     {row.images?.[0]&&<img src={row.images[0]} loading="lazy" referrerPolicy="no-referrer" className="h-14 w-14 rounded object-cover" alt=""/>}
     <div className="min-w-40 flex-1">
      <a href={row.url||'https://www.goofish.com/item?id='+encodeURIComponent(row.item)} target="_blank" rel="noreferrer" className="font-medium">{row.title} <ExternalLink className="inline" size={13}/></a>
      <p className="mt-1 text-sm text-slate-600">{row.price!=null&&'¥'+row.price+'　'}{row.seller_url?<a href={row.seller_url} target="_blank" rel="noreferrer">{row.seller||row.seller_url}</a>:row.seller}</p>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-sm tabular-nums text-slate-700">{/* 指标缺失保留空值，累计值与实际净增同时可见。 */}{metrics.map(/* 每个指标读取对应累计值和变化量。 */key=>{
       /** 变化值与累计值都来自该商品同一份观测。 */
       const change=changes[key],count=row.counts[key];
       return <div key={key}><span>{labels[key]}净增 </span>
        <strong title={change?clock.format(change.from*1000)+' 至 '+clock.format(change.to*1000):undefined} className={change&&change.delta>0?'text-emerald-700':'text-slate-800'}>{change?(change.delta>0?'+':'')+change.delta.toLocaleString('zh-CN'):'数据不足'}</strong>
        <div className="text-xs text-slate-500">{count==null?'未采到':'累计 '+count.toLocaleString('zh-CN')}</div></div>
      })}</div>
      {score&&changes.want_count&&changes.want_count.delta>0&&<GrowthScoreLine key={days} score={score} evidence={history.growth_evidence?.[row.item]} delta={changes.want_count.delta}/>}
      {(row.category||row.file_evidence)&&<p className="mt-1 text-xs text-slate-500">{row.category&&'闲鱼商品分类 · '+row.category+'　'}{row.file_evidence&&'卖家描述含「'+row.file_evidence+'」'}</p>}
      {periods.map(/* 共用读数的指标合并展示，各自的跨度与服务端排序口径一致。 */period=>{
       /** 当前组的真实秒差，所选窗口仅用于判断短期变化。 */
       const seconds=period.to-period.from;
       return <div key={period.from+'-'+period.to} className="mt-1 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs tabular-nums text-slate-500">
        {periods.length>1&&<span className="font-medium text-slate-700">{period.names.join('、')}</span>}
        <span>对比起点 <strong className="text-slate-800">{clock.format(period.from*1000)}</strong></span>
        <span>对比终点 <strong className="text-slate-800">{clock.format(period.to*1000)}</strong></span>
        <span>对比跨度 <strong className="text-slate-800">{comparisonDuration(seconds,sinceEntry)}</strong></span>
        {!sinceEntry&&seconds<Number(days)*86400-7200&&<span className="text-amber-700">短期变化</span>}
       </div>;
      })}
      <div className="mt-1 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-xs text-slate-500">
       {(!sinceEntry||!periods.length||periods.some(/* 首读晚于入库时单列真实入库时间。 */period=>period.from!==row.collected_at))&&<span>{sinceEntry?'入库时间':'入库时间（不参与净增计算）'} <strong className="text-slate-800">{row.collected_at?clock.format(row.collected_at*1000):'—'}</strong></span>}
       {!periods.length&&latest!=null&&<span>最新读数 <strong className="text-slate-800">{clock.format(latest*1000)}</strong></span>}
       {result&&result.result!=='complete'&&<span className="text-amber-700">{result.result==='pending'?'待复查':result.result==='partial'?'指标待补齐':'未取得有效读数'}</span>}
      </div>
     </div>
     <div className="flex flex-wrap items-center gap-3">
      <button type="button" className={watched?control.replace('text-slate-700','text-red-400'):control} disabled={busy} onClick={/* 切换当前商品的观察关系。 */()=>onWatch(row.item,!watched)}>{watched?'移出观察':'加入观察'}</button>
      {renderAction?.(row.item,(currentPage-1)*pageSize+index+1)}
     </div>
    </li>
   })}</ul>}
  {rows.length>0&&<nav aria-label="升温商品分页" className="flex flex-wrap items-center justify-between gap-3 text-sm text-slate-600">
   <span>共 {rows.length} 件 · 每页 {pageSize} 件</span>
   <div className="flex items-center gap-3">
    <button type="button" className={control} disabled={currentPage<=1} onClick={/* 在本地快照中显示前一页。 */()=>setPage(currentPage-1)}>上一页</button>
    <span>第 {currentPage} / {pages} 页</span>
    <button type="button" className={control} disabled={currentPage>=pages} onClick={/* 在本地快照中显示后一页。 */()=>setPage(currentPage+1)}>下一页</button>
   </div>
  </nav>}
 </div>
}
