/** 采集统计中账号仅标记来源，所有榜单跨账号去重。 */
export type Diagnostics={
 /** 上一份成功替换的榜单，各件商品只计入一个主要原因。 */
 last?:{
  /** 任务使用的采集账号。 */
  account:string;
  /** 在历史或导入中已保存的商品数。 */
  archived:number;
  /** 六小时内商品卡与策略均相同的淘汰数。 */
  recent:number;
  /** 未确认在售的件数。 */
  unavailable:number;
  /** 价格不符合策略的件数。 */
  price:number;
  /** 缺少明确网盘发货说明的件数。 */
  delivery:number;
  /** 缺少排序指标的件数。 */
  missing:number;
 }|null;
 /** 七日内按采集账号汇总轮数、有效详情和新增上榜商品数。 */
 accounts:{
  /** 任务使用的采集账号。 */
  account:string;
  /** 近七天任务次数。 */
  runs:number;
  /** 返回有效详情的总件数。 */
  details:number;
  /** 本账号贡献的新增入榜件数。 */
  ranked:number;
 }[];
};

/** 展开后说明当前批次的筛选原因和各个账号近七天的有效率。 */
export function CollectionDetails({data,accounts}:{/* 最近一次采集与七日汇总。 */data:Diagnostics;/* 用于解析账号名。 */accounts:{
  /** 当前用户可选择的账号。 */
  id:string;
  /** 账号管理的昵称。 */
  nickname:string;
 }[]}){
 /** 优先展示用户可识别的昵称。 */
 const label=(/* 已保存的来源账号标识。 */id:string)=>accounts.find(/* 当前用户可选的账号。 */a=>a.id===id)?.nickname||id||'未知账号';
 /** 最近一次换榜的统计独立于最新进行中的任务。 */
 const last=data.last;
 if(!last&&!data.accounts.length)return null;
 return <details className="border-t border-slate-200 pt-3">
  <summary className="cursor-pointer font-medium text-slate-700">筛选详情与账号效率</summary>
  {last&&<p className="mt-2 leading-6">{label(last.account)} · 非在售 {last.unavailable} 件 · 价格不符 {last.price} 件 · 非虚拟商品或未确认百度网盘交付 {last.delivery} 件 · 缺排序指标 {last.missing} 件</p>}
  <p className="mt-3 text-xs">近 7 天入榜率按新增入榜数除以已读详情数计算</p>
  {data.accounts.map(/* 每个采集账号单独汇总已读与入榜件数。 */row=><div key={row.account} className="mt-2 flex flex-wrap justify-between gap-2">
   <span>{label(row.account)} · {row.runs} 轮</span>
   <span className="tabular-nums">详情 {row.details} 件 · 入榜 {row.ranked} 件 · <strong>{row.details?(100*row.ranked/row.details).toFixed(1)+'%':'—'}</strong></span>
  </div>)}
 </details>;
}
