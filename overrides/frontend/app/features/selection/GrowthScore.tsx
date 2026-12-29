import {useState} from 'react';

/** 窗口内正增长商品的实际分值，按后台精度展示，不参与前端排序。 */
export type GrowthScore = {
 /** 折算后选品总分。 */
 total:number;
 /** 依次为需求、竞争、多卖家、新品与增速、店铺成交的实际贡献。 */
 points:[number,number,number,number,number];
 /** 未发布筛选前，同一可比组内的最高净增。 */
 peak:number;
 /** 该商品确实被新品探索位提前。 */
 explore?:boolean;
 /** 入库累计的最新观测已过期，不使用近期证据。 */
 stale?:boolean;
};

/** 四个窗口共用同一批近期卖家样本和本用户的成交汇总。 */
export type GrowthEvidence = {
 /** 可识别的具体用途，空串表示仅参考本商品。 */
 topic:string;
 /** 近七天样本中的独立卖家数。 */
 sellers:number;
 /** 完整日窗口终点接近的卖家数。 */
 measured:number;
 /** 同期想要净增为正的卖家数。 */
 rising:number;
 /** 增长分布达到独立卖家验证条件。 */
 verified:boolean;
 /** 这个方向在七天内首次出现。 */
 new:boolean;
 /** 连续两天有可比数据的卖家数。 */
 paired:number;
 /** 净增为正且比前一天更快的卖家数。 */
 faster:number;
 /** 本用户已成交或在售满七天的同类商品数。 */
 tested:number;
 /** 其中有近三十天有效成交的商品数。 */
 sold:number;
 /** 近三十天有效付款单数，扣除全额退款。 */
 paid:number;
};

/** 只在普通想要排序下展开本窗口的原始分项。 */
type Props = {
 /** 当前窗口的评分。 */
 score:GrowthScore;
 /** 归属于这件商品的有效样本。 */
 evidence?:GrowthEvidence;
 /** 页面显示的想要实际净增。 */
 delta:number;
};

/** 优先说明为什么被提前，再展示有依据的主要信号，最多两个标签。 */
function reasons(/* 后台打分和观测依据。 */score:GrowthScore,/* 无可用佐证时只展示需求分。 */facts?:GrowthEvidence){
 /** 短标签只概括本次计分，不根据当前页序号猜测探索位。 */
 const tags:string[]=[];
 if(score.explore)tags.push('新品探索');
 if(facts?.verified)tags.push('多卖家验证');
 if(facts?.paid)tags.push('同类有成交');
 if(score.points[0]>=20)tags.push('需求得分高');
 if(facts?.faster)tags.push(facts.topic?'同类加速':'增长加速');
 if(facts?.new&&!score.explore)tags.push('新方向');
 if(!score.points.slice(1).some(Boolean))tags.push('仅需求分');
 return tags.slice(0,2);
}

/** 点击整行查看得分明细，手机和键盘均可操作。 */
export default function GrowthScoreLine({score,evidence,delta}:Props){
 /** 在同一窗口刷新时保留展开状态，换窗口由父级重新挂载。 */
 const [open,setOpen]=useState(false);
 /** 陈旧的入库累计即使能匹配其他窗口的样本也不引用。 */
 const facts=score.stale?undefined:evidence;
 /** 只有识别出同一用途的商品才有跨卖家验证和成交依据。 */
 const topic=facts?.topic?facts:undefined;
 /** 标题尚未归类时仍可以观察这个链接本身的加速。 */
 const speed=facts?.paired
  ?(topic?facts.paired+' 家中有 '+facts.faster+' 家加速':facts.faster?'本商品增长加速':'本商品未加速')
  :'增速数据不足';
 /** 每行使用后台折算后的实得分，名义上限用于解释分值范围。 */
 const rows=[
  ['真实需求',25,'想要净增 +'+delta.toLocaleString('zh-CN')+'，同组最高 +'+score.peak.toLocaleString('zh-CN')],
  ['竞争程度',25,!topic?'数据不足':('样本 '+topic.sellers+' 家，'+(topic.measured<2?'可比卖家不足':topic.measured+' 家可比'))],
  ['多卖家验证',20,!topic||topic.measured<2?'数据不足':topic.measured+' 家中有 '+topic.rising+' 家同步升温'+(topic.verified?'，通过验证':topic.rising>=2?'，增长集中在一家':'')],
  ['新品与增速',15,(facts?.new?'近 7 天新方向，':'')+speed],
  ['店铺成交',15,topic?.tested?'近 30 天同类 '+topic.paid+' 单，'+topic.tested+' 件中 '+topic.sold+' 件有成交':'数据不足'],
 ] as const;
 return <div className="mt-1 text-xs text-slate-600">
  <button type="button" aria-expanded={open} onClick={/* 只切换说明，不提交页面操作。 */()=>setOpen(!open)}
   className="flex flex-wrap items-center gap-1 rounded py-1 text-left">
   <span className="inline-flex items-center gap-1 font-medium text-blue-700">
    选品评分 <strong className="tabular-nums">{score.total.toFixed(1)}</strong>
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden="true">
     <circle cx="8" cy="8" r="6.5"/><path d="M8 7v4M8 4.5v1" strokeLinecap="round"/>
    </svg>
   </span>
   {reasons(score,facts).map(/* 探索位和验证结果使用不同底色。 */tag=><span key={tag} className={'rounded px-1.5 py-0.5 '+(tag==='新品探索'?'bg-blue-50 text-blue-700':tag==='仅需求分'?'bg-slate-100 text-slate-600':'bg-emerald-50 text-emerald-700')}>{tag}</span>)}
  </button>
  {open&&<div className="mt-1 max-w-lg rounded-lg border border-slate-200 bg-slate-50 p-3 leading-5">
   {score.explore&&<p className="mb-1 font-medium text-blue-700">新品探索让这件商品提前展示。每组每 5 个位置可留 1 个给新方向。</p>}
   {score.stale?<p className="mb-1">最近读数超过 18 小时，仅计算累计需求分。</p>:
    facts&&<p className="mb-1">{topic?'同类样本 · '+topic.topic+'，按同期近 24 小时的想要净增比较。':'暂未识别同类商品，仅参考本商品的想要净增和增速。'}</p>}
   <dl>{rows.map(/* 分项顺序与后端实际计分向量一致。 */([label,limit,reason],index)=>
    <div key={label} className="flex flex-wrap items-baseline gap-x-3 py-0.5">
     <dt className="w-16 text-slate-700">{label}</dt>
     <dd className="w-16 font-semibold tabular-nums text-slate-800">{score.points[index].toFixed(1)} / {limit}</dd>
     <dd className="min-w-0 break-words">{reason}</dd>
    </div>)}</dl>
   <p className="mt-2 border-t border-slate-200 pt-2 text-slate-500">需求分按同组净增计算。其余四项按净增 ÷（净增 + 4）折算，表中已显示实得分。数据不足的部分不加分。评分仅用于同组排序。</p>
  </div>}
 </div>
}
