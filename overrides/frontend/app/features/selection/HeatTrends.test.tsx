// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import HeatTrends,{type HeatHistory} from './HeatTrends';

afterEach(cleanup);

/** 暂停仅对在途复查开放，复查提交同时受页面、其他任务和平台状态约束。 */
it.each([
 {name:'空闲',state:'done',busy:false,reviewBusy:false,readPaused:false,count:1,pauseRequested:false,pauseDisabled:true,reviewDisabled:false},
 {name:'已暂停后空闲',state:'done',busy:false,reviewBusy:false,readPaused:false,count:1,pauseRequested:true,pauseDisabled:true,reviewDisabled:false},
 {name:'复查排队',state:'queued',busy:false,reviewBusy:true,readPaused:false,count:1,pauseRequested:false,pauseDisabled:false,reviewDisabled:true},
 {name:'复查运行',state:'running',busy:false,reviewBusy:true,readPaused:false,count:1,pauseRequested:false,pauseDisabled:false,reviewDisabled:true},
 {name:'暂停处理中',state:'running',busy:false,reviewBusy:true,readPaused:false,count:1,pauseRequested:true,pauseDisabled:true,reviewDisabled:true},
 {name:'其他手动读取',state:'done',busy:false,reviewBusy:true,readPaused:false,count:1,pauseRequested:false,pauseDisabled:true,reviewDisabled:true},
 {name:'平台暂停',state:'done',busy:false,reviewBusy:false,readPaused:true,count:1,pauseRequested:false,pauseDisabled:true,reviewDisabled:true},
 {name:'没有可复查商品',state:'done',busy:false,reviewBusy:false,readPaused:false,count:0,pauseRequested:false,pauseDisabled:true,reviewDisabled:true},
 {name:'暂停请求提交中',state:'running',busy:true,reviewBusy:true,readPaused:false,count:1,pauseRequested:false,pauseDisabled:true,reviewDisabled:true},
])('$name 时分别控制暂停和复查提交',(/* 当前页面、后台任务和平台读取状态。 */sample)=>{
 /** 任务状态与商品数量均来自已加载快照。 */
 const history:HeatHistory={enabled:true,watched:[],windows:{'1':[]},review_count:sample.count,
  review:{state:sample.state,message:'',created:1700000000,pause_requested:sample.pauseRequested}};
 /** 暂停回调仅应在复查排队或运行时触发。 */
 const onPause=vi.fn();
 /** 复查回调仅应在空闲且存在商品时触发。 */
 const onReview=vi.fn();
 render(<HeatTrends history={history} busy={sample.busy} reviewBusy={sample.reviewBusy} readPaused={sample.readPaused}
  onWatch={vi.fn()} onPause={onPause} onReview={onReview}/>);
 /** 收到暂停请求后显示处理中，直到后台任务结束。 */
 const pause=screen.getByRole('button',{name:sample.pauseRequested&&['queued','running'].includes(sample.state)?'正在暂停…':'暂停复查'}) as HTMLButtonElement;
 /** 排队与运行中的复查使用进行中文案。 */
 const review=screen.getByRole('button',{name:['queued','running'].includes(sample.state)?'复查进行中…':'复查一次'}) as HTMLButtonElement;
 expect(pause.disabled).toBe(sample.pauseDisabled);
 expect(review.disabled).toBe(sample.reviewDisabled);
 fireEvent.click(pause);
 fireEvent.click(review);
 expect(onPause).toHaveBeenCalledTimes(sample.pauseDisabled?0:1);
 expect(onReview).toHaveBeenCalledTimes(sample.reviewDisabled?0:1);
});

/** 生成实际净增快照，静态商品用于检验观察视图保留全部观察记录。 */
const row=(id:number,delta=1)=>({item:String(id),title:'资源 '+id,collected_at:1700000000,at:1700000000,samples:2,available:true,
 counts:{want_count:10},change:{want_count:{delta,from:1699913600,to:1700000000}},rising_sellers:1});

/** 新导入的两次读数直接显示实际跨度，涵盖分钟和不足整小时的情况。 */
it.each([
 {seconds:11*3600,label:'11 小时'},
 {seconds:15,label:'15 秒'},
 {seconds:60,label:'1 分钟'},
 {seconds:90,label:'1 分钟 30 秒'},
 {seconds:39630,label:'11 小时 30 秒'},
 {seconds:86399,label:'23 小时 59 分钟 59 秒'},
 {seconds:86452,label:'24 小时 52 秒'}
])('展示实际对比跨度 $label',(/* 两次真实观测的间隔及期望显示文案。 */sample)=>{
 /** 最近读数与首次读数均来自该商品已有记录。 */
 const product={...row(100001),change:{want_count:{delta:1,from:1700000000-sample.seconds,to:1700000000}}};
 /** 不足所选窗口的数据依然属于已导入的可比记录。 */
 const history:HeatHistory={enabled:false,watched:[],windows:{'1':[product]},history_ids:{'1':[product.item]}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('对比跨度').textContent).toBe('对比跨度 '+sample.label);
 expect(screen.getByText('+1').getAttribute('title')).toContain(' 至 ');
});

it('默认显示历史增长、持平、下降及缺少基线记录，勾选后显示全部观察记录',()=>{
 /** 全量两件升温商品中仅一件被观察，第三件被观察但没有净增。 */
 const a=row(100001),b=row(100002),staticRow=row(100003,0);
 /** 观察关系与正增长结果分别由服务端提供。 */
 const history:HeatHistory={enabled:true,watched:[a.item,staticRow.item],windows:{'1':[a,b,staticRow,row(100004,-2),{...row(100005),change:{}}]},history_ids:{'1':[a.item,b.item,staticRow.item,'100004','100005']},rising_windows:{'1':[a,b]}};
 /** 记录列表中的观察关系更新请求。 */
 const onWatch=vi.fn();
 render(<HeatTrends history={history} busy={false} onWatch={onWatch} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('共 5 件 · 每页 10 件')).toBeTruthy();
 expect(screen.getByText('-2')).toBeTruthy();
 expect(screen.getByRole('link',{name:'资源 100005'})).toBeTruthy();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getByText('共 2 件 · 每页 10 件')).toBeTruthy();
 expect(screen.queryByRole('link',{name:'资源 100002'})).toBeNull();
 expect(screen.getAllByText('+1')).toHaveLength(1);
 expect(screen.queryByText(/管理重点观察/)).toBeNull();
 expect(screen.getByRole('link',{name:'资源 100003'})).toBeTruthy();
 fireEvent.click(screen.getAllByRole('button',{name:'移出观察'})[1]);
 expect(onWatch).toHaveBeenCalledWith('100003',false);
});

it('十一条观察记录含缺失、零增和负增时全部分页展示，切换窗口保持完整名单',()=>{
 /** 两件正增长观察商品与九件其他状态，另有一件未观察的正增长商品。 */
 const watched:Array<HeatHistory['windows'][string][number]>=[2,2,-1,0,0,0,0,0,0,0,0].map(/* 每个指标变化及索引对应一个观察商品。 */(delta,index)=>row(300000+index,delta));
 /** 缺少样本的观察商品继续保留在列表中。 */
 const missing={...watched[10],at:null,samples:0,available:false,counts:{},change:{}};
 watched[10]=missing;
 /** 未观察的商品只能出现在默认正增长结果中。 */
 const untracked=row(400000);
 /** 三天和七天尚无基线，观察记录仍使用服务端完整快照。 */
 const all=[...watched,untracked];
 /** 完整观察记录独立于各窗口的正增长结果。 */
 const history:HeatHistory={enabled:true,watched:watched.map(/* 观察关系独立于指标变化。 */item=>item.item),
  windows:{'1':all,'3':all,'7':all},rising_windows:{'1':[watched[0],watched[1],untracked],'3':[],'7':[]}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('共 3 件 · 每页 10 件')).toBeTruthy();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getByText('共 11 件 · 每页 10 件')).toBeTruthy();
 expect(screen.queryByRole('link',{name:'资源 400000'})).toBeNull();
 expect(screen.getByText('-1')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'下一页'}));
 expect(screen.getByRole('link',{name:'资源 300010'})).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'近 3 天'}));
 expect(screen.getByText('共 11 件 · 每页 10 件')).toBeTruthy();
 expect(screen.getByText('第 1 / 2 页')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'近 7 天'}));
 expect(screen.getByText('共 11 件 · 每页 10 件')).toBeTruthy();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.queryByRole('link',{name:'资源 300000'})).toBeNull();
});

it('全部历史升温商品分页展示，切换窗口和筛选重置页码',()=>{
 /** 七十一条已加载快照跨八页，服务端没有五十条截断。 */
 const rows=Array.from({length:71},/* 使用索引构造稳定且唯一的商品 ID。 */(_,index)=>row(200000+index));
 /** 各窗口的分页与覆盖率使用同一份服务端快照。 */
 const history:HeatHistory={enabled:false,watched:[rows[0].item],windows:{'1':rows,'3':[],'7':[]},rising_windows:{'1':rows,'3':[],'7':[]},window_counts:{'3':{total:71,comparable:0,rising:0}}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('共 71 件 · 每页 10 件')).toBeTruthy();
 /** 逐页检查完整结果能够到达第八页。 */
 for(let /* 每次循环前进到下一页。 */ page=2;page<=8;page++)fireEvent.click(screen.getByRole('button',{name:'下一页'}));
 expect(screen.getByText('第 8 / 8 页')).toBeTruthy();
 expect(screen.getByRole('link',{name:'资源 200070'})).toBeTruthy();
 expect((screen.getByRole('button',{name:'下一页'}) as HTMLButtonElement).disabled).toBe(true);
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getByText('第 1 / 1 页')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'近 3 天'}));
 expect(screen.queryByText('第 1 / 1 页')).toBeNull();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getByText(/具备本窗口可比数据 0 件/)).toBeTruthy();
});

/** 后续提交的任务可能尚未读取这件商品，不能将任务时间代入净增。 */
it('按商品的两次实际读数显示起止时间与整秒跨度，任务提交时间只出现在顶部',()=>{
 /** 同一组时间只显示一次，三项净增均以同一快照为准。 */
 const period={from:1797210372,to:1797296824};
 /** 首次保存比本窗口起点更早，最近一次复查任务又晚于该商品最后读数。 */
 const product={...row(500001),collected_at:1796805230,at:period.to,
  counts:{want_count:740,collect_count:518,browse_count:9255},
  change:{want_count:{...period,delta:86},collect_count:{...period,delta:61},browse_count:{...period,delta:1057}}};
 /** 任务还未产生新的商品快照。 */
 const history:HeatHistory={enabled:false,watched:[],windows:{'1':[product]},history_ids:{'1':[product.item]},
  progress:{[product.item]:{result:'complete',attempted:period.to,recorded:period.to}},
  review:{state:'queued',message:'已提交复查任务',created:1797307203}};
 /** 后台任务刷新时，商品数据随收到的真实读数更新。 */
 const {rerender}=render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByRole('status').textContent).toContain('2026-12-15 12:00:03');
 expect(screen.getByRole('listitem').textContent).not.toContain('12:00:03');
 expect(screen.getByText('入库时间（不参与净增计算）').textContent).toBe('入库时间（不参与净增计算） 2026-12-09 16:33:50');
 expect(screen.getByText('对比起点').textContent).toBe('对比起点 2026-12-14 09:06:12');
 expect(screen.getByText('对比终点').textContent).toBe('对比终点 2026-12-15 09:07:04');
 expect(screen.getByText('对比跨度').textContent).toBe('对比跨度 24 小时 52 秒');
 expect(screen.getByText('+86')).toBeTruthy();
 expect(screen.getByText('+61')).toBeTruthy();
 expect(screen.getByText('+1,057')).toBeTruthy();
 rerender(<HeatTrends history={{...history,review:{state:'blocked',message:'读取已中断',created:1797307503}}} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByRole('status').textContent).toContain('2026-12-15 12:05:03');
 expect(screen.getByText('对比跨度').textContent).toBe('对比跨度 24 小时 52 秒');
 /** 新读数到达后仅对比区间和净增发生变化。 */
 const next={...product,at:period.to+86400,change:{want_count:{from:period.to,to:period.to+86400,delta:2}}};
 rerender(<HeatTrends history={{...history,windows:{'1':[next]}}} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('对比跨度').textContent).toBe('对比跨度 24 小时');
 expect(screen.getByText('对比终点').textContent).toBe('对比终点 2026-12-16 09:07:04');
 expect(screen.getByText('入库时间（不参与净增计算）').textContent).toBe('入库时间（不参与净增计算） 2026-12-09 16:33:50');
});

it('按指标合并相同的对比区间，切换窗口后使用该窗口的真实跨度',()=>{
 /** 三项指标中收藏的早期读数缺失，其他两项可共用一天前的读数。 */
 const product=row(500002);
 /** 三天窗口的首次读数比最新读数早整三天。 */
 const history:HeatHistory={enabled:false,watched:[],history_ids:{'1':[product.item],'3':[product.item]},windows:{
  '1':[{...product,change:{...product.change,browse_count:product.change.want_count,collect_count:{delta:1,from:1699999940,to:1700000000}}}],
  '3':[{...product,change:{want_count:{delta:10,from:1699740800,to:1700000000}}}]}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('想要、浏览').parentElement?.textContent).toContain('24 小时');
 expect(screen.getByText('收藏').parentElement?.textContent).toContain('1 分钟');
 expect(screen.getByText('短期变化')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'近 3 天'}));
 expect(screen.getByText('对比跨度').textContent).toBe('对比跨度 72 小时');
 expect(screen.queryByText('短期变化')).toBeNull();
 expect(screen.queryByText('想要、浏览')).toBeNull();
});

it('暂无有效区间时只展示已有的真实读数，缺失时间保持为空',()=>{
 /** 单次观测、旧版历史、未采到数据均无可比区间。 */
 const product={...row(500003),collected_at:undefined,change:{},samples:1};
 /** 旧记录回退到该商品最后有效复查时间，不能使用尝试时间。 */
 const history:HeatHistory={enabled:false,watched:[],history_ids:{'1':['500003','500004','500005']},windows:{
  '1':[product,{...product,item:'500004',at:null,samples:0},{...product,item:'500005',at:null,samples:0}]},
  progress:{'500004':{result:'missing',attempted:1700000010,recorded:1699999999}}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.queryByText(/复查提交时间|对比跨度|对比起点|对比终点/)).toBeNull();
 expect(screen.getAllByText('最新读数')).toHaveLength(2);
 expect(screen.getByText('2023-11-15 06:13:19')).toBeTruthy();
 expect(screen.getByText('2023-11-15 06:13:20')).toBeTruthy();
 expect(screen.getAllByText('入库时间（不参与净增计算）')[0].textContent).toBe('入库时间（不参与净增计算） —');
});

it('观察筛选旁显示完整观察数量与容量，并随服务端数据刷新',()=>{
 /** 数量来自完整观察关系，独立于当前窗口的可比较结果。 */
 const history:HeatHistory={enabled:false,watched:Array.from({length:9},/* 每个索引对应一个真实观察关系。 */(_,index)=>String(600000+index)),watch_limit:20,windows:{'1':[]}};
 /** 页面刷新复用同一组件实例，验证数量由服务端数据直接派生。 */
 const {rerender}=render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('9/20')).toBeTruthy();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getByText('9/20')).toBeTruthy();
 rerender(<HeatTrends history={{...history,watched:history.watched.slice(1)}} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('8/20')).toBeTruthy();
 rerender(<HeatTrends history={{...history,watched:[],watch_limit:undefined}} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('0/20')).toBeTruthy();
 rerender(<HeatTrends history={{...history,watch_limit:30}} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('9/30')).toBeTruthy();
});

it('升温记录沿用榜单行布局、主图、卖家、序号与入库时间（不参与净增计算），移出观察文字浅红',()=>{
 /** 商品主图及链接来自已保存的展示信息。 */
 const product={...row(700001),price:'1.50',images:['/fixture.png'],url:'/item',seller:'资料店',seller_url:'/seller',file_evidence:'百度网盘'};
 /** 观察关系只决定按钮文字颜色，发布操作保持可用。 */
 const history:HeatHistory={enabled:false,watched:[product.item],windows:{'1':[product]},rising_windows:{'1':[product]}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()} renderAction={/* 发布入口绑定当前商品。 */item=><button>发布 {item}</button>}/>);
 expect(screen.getByRole('link',{name:'资源 700001'}).closest('li')?.className).toBe('flex flex-wrap items-center gap-3 py-3');
 expect(document.querySelector('img')?.className).toBe('h-14 w-14 rounded object-cover');
 expect(screen.getByRole('link',{name:'资料店'}).getAttribute('href')).toBe('/seller');
 expect(screen.getByLabelText('第 1 条').textContent).toBe('1');
 expect(screen.getByText(/入库时间（不参与净增计算）/)).toBeTruthy();
 expect(screen.queryByText(/最近采集|核验时间/)).toBeNull();
 expect(screen.getByRole('button',{name:'移出观察'}).className).toContain('text-red-400');
 expect(screen.getByRole('button',{name:'发布 700001'})).toBeTruthy();
});


it('仅看重点观察在净增相同时优先展示导入待发布商品，默认升温顺序保持原样',()=>{
 /** 十二条完整观察记录中，最后两条导入待发布商品原本位于第二页。 */
 const rows=Array.from({length:12},/* 索引对应服务端已有的稳定商品顺序。 */(_,index)=>row(800000+index));
 /** 同一快照既供默认升温榜使用，也包含完整观察关系。 */
 const history:HeatHistory={enabled:false,watched:rows.map(/* 每条记录均已被观察。 */item=>item.item),windows:{'1':rows},rising_windows:{'1':rows}};
 /** 观察排序直接使用父页面按目标账号生成的优先 ID。 */
 const priorityItems=new Set(['800010','800011']);
 /** 更新优先集合模拟发布结果刷新，保留用户当前的观察筛选。 */
 const {rerender}=render(<HeatTrends history={history} priorityItems={priorityItems} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getAllByRole('link').map(/* 商品链接顺序对应默认升温排名。 */link=>link.textContent?.trim())).toEqual(rows.slice(0,10).map(/* 预期标题沿用输入顺序。 */item=>item.title));
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getAllByRole('link').map(/* 观察排序发生在分页之前。 */link=>link.textContent?.trim())).toEqual([rows[10],rows[11],...rows.slice(0,8)].map(/* 同组商品保持原顺序。 */item=>item.title));
 expect(screen.getByText('共 12 件 · 每页 10 件')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'下一页'}));
 expect(screen.getAllByRole('link').map(/* 第二页继续保留其余观察记录。 */link=>link.textContent?.trim())).toEqual([rows[8].title,rows[9].title]);
 fireEvent.click(screen.getByRole('button',{name:'上一页'}));
 rerender(<HeatTrends history={history} priorityItems={new Set(['800011'])} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect((screen.getByLabelText(/^仅看重点观察/) as HTMLInputElement).checked).toBe(true);
 expect(screen.getAllByRole('link')[0].textContent?.trim()).toBe(rows[11].title);
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getAllByRole('link').map(/* 离开观察视图恢复服务端升温顺序。 */link=>link.textContent?.trim())).toEqual(rows.slice(0,10).map(/* 默认榜单不采用发布优先级。 */item=>item.title));
 expect(history.windows['1'].map(/* 输入快照没有被观察排序原地修改。 */item=>item.item)).toEqual(rows.map(/* 原始商品 ID 仍按服务端顺序保存。 */item=>item.item));
});

it('9 日至 15 日的六天差值不能显示为一天净增',/* 拦截跨时段的历史响应。 */()=>{
 /** 起点和终点相距六天。 */
 const product={...row(500006),change:{want_count:{from:1796788800,to:1797307200,delta:999}}};
 /** 接口将其错误归入一天窗口。 */
 const history:HeatHistory={enabled:false,watched:[],history_ids:{'1':[product.item]},windows:{'1':[product]}};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.queryByText('+999')).toBeNull();
 expect(screen.queryByText('对比跨度')).toBeNull();
 expect(screen.getAllByText('数据不足').length).toBeGreaterThan(0);
});

it('仅看未发布先筛选再分页，随窗口和发布结果更新，可叠加重点观察',()=>{
 /** 发布状态独立于采集时间和观察名单。 */
 const rows=Array.from({length:15},/* 每件商品独立参与排序。 */(_,i)=>row(800000+i,i-4));
 /** 用同一份快照验证窗口切换不会清除复选框。 */
 const history:HeatHistory={enabled:true,watched:['800000','800004'],windows:{'1':rows,'3':rows,'7':rows},
  history_ids:{'1':rows.map(r=>r.item),'3':rows.map(r=>r.item),'7':rows.map(r=>r.item)}};
 /** 前三件已发布，余下十二件中一件零增长、一件负增长。 */
 const props={history,busy:false,publishedItems:new Set(['800000','800001','800002']),onWatch:vi.fn(),onPause:vi.fn(),onReview:vi.fn()};
 /** 复用当前窗口模拟目标账号更新。 */
 const {rerender}=render(<HeatTrends {...props}/>);
 /** 未发布状态按所选账号过滤。 */
 const filter=screen.getByRole('checkbox',{name:'仅看未发布'}) as HTMLInputElement;
 expect(filter.checked).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'下一页'}));
 fireEvent.click(filter);
 expect(screen.getByText('第 1 / 2 页')).toBeTruthy();
 expect(screen.getByText('共 12 件 · 每页 10 件')).toBeTruthy();
 expect(screen.getByText(/未发布共 12 件，具备本窗口可比数据 12 件，升温 10 件/)).toBeTruthy();
 expect(screen.queryByText('资源 800000')).toBeNull();
 expect(screen.getByText('资源 800012')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'近 7 天'}));
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(filter.checked).toBe(true);
 expect(screen.getByText('共 1 件 · 每页 10 件')).toBeTruthy();
 expect(screen.getByText('资源 800004')).toBeTruthy();
 rerender(<HeatTrends {...props} publishedItems={new Set([...props.publishedItems,'800004'])}/>);
 expect(screen.getByText('当前筛选条件下暂无未发布商品。')).toBeTruthy();
 fireEvent.click(filter);
 expect(screen.getByText('共 2 件 · 每页 10 件')).toBeTruthy();
 expect(props.onReview).not.toHaveBeenCalled();
 expect(props.onWatch).not.toHaveBeenCalled();
});

/** 累计榜复用同一来源的元数据，缺少记录时不能误用日增。 */
it('入库至今按实测累计净增排序，保留筛选和每日独立起点',()=>{
 /** 两条来源在日榜与累计榜顺序相反。 */
 const day=[row(100001,9),row(100002,1)];
 /** 入库超过三十天，仍应展示真实跨度。 */
 const from=1700000000,to=from+41*86400;
 /** 旧的已发布来源应能被未发布筛选排除。 */
 const history:HeatHistory={enabled:false,watched:['100001'],windows:{'1':day},
  history_ids:{'1':['100001','100002'],entry:['100002','100001']},
  entry_rows:[{item:'100002',change:{want_count:{delta:60,from,to}}},
   {item:'100001',at:to,counts:{want_count:132},change:{want_count:{delta:36,from,to},
    collect_count:{delta:12,from:from+1000,to},browse_count:{delta:449,from,to}}}]};
 render(<HeatTrends history={history} busy={false} publishedItems={new Set(['100002'])} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.getByText('+9')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'入库至今'}));
 expect(screen.getAllByRole('listitem')[0].textContent).toContain('资源 100002');
 fireEvent.click(screen.getByLabelText('仅看未发布'));
 expect(screen.queryByText('+60')).toBeNull();
 expect(screen.getByText('+36')).toBeTruthy();
 expect(screen.getByText('+12')).toBeTruthy();
 expect(screen.getByText('+449')).toBeTruthy();
 expect(screen.getByText('累计 132')).toBeTruthy();
 expect(screen.getByText('41 天')).toBeTruthy();
 expect(screen.queryByText('短期变化')).toBeNull();
 expect(screen.queryByText('入库时间（不参与净增计算）')).toBeNull();
 fireEvent.click(screen.getByRole('checkbox',{name:/仅看重点观察/}));
 expect(screen.getAllByRole('listitem')).toHaveLength(1);
 fireEvent.click(screen.getByRole('button',{name:'近 24 小时'}));
 expect(screen.getByText('+9')).toBeTruthy();
 expect(screen.queryByText('+36')).toBeNull();
});

/** 读数晚于入库或只有一条时，保留实测时间和缺失提示。 */
it('累计窗口拒绝早于入库的对比，缺少快照时不显示其他商品',()=>{
 /** 模拟旧库中入库前的历史样本。 */
 const history:HeatHistory={enabled:true,watched:[],windows:{'1':[row(100001)]},
  history_ids:{entry:['100001','100002']},entry_rows:[{item:'100001',change:row(100001,20).change},{item:'100002',change:{}}]};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 fireEvent.click(screen.getByRole('button',{name:'入库至今'}));
 expect(screen.getAllByRole('listitem')).toHaveLength(1);
 expect(screen.queryByText('+20')).toBeNull();
 expect(screen.getAllByText('数据不足')).toHaveLength(3);
});

/** 同一榜单含跨页的高增长短样本，默认列表仍保留原来的跨度顺序。 */
it('观察按净增跨页排序，短期变化保留原值，发布优先级只用于并列',()=>{
 /** 完整时段的导入商品原本都在前面，短期商品不是导入商品。 */
 const full=Array.from({length:11},/* 构造不同净增的完整时段读数。 */(_,i)=>row(710000+i,11-i));
 /** 短时间的实测净增与第三位并列，按日折算则会错误地升至第一。 */
 const short={...row(720000),change:{want_count:{from:1699960400,to:1700000000,delta:9}}};
 /** 测试中的并列项优先展示待发布的导入商品。 */
 const all=[...full,short];
 /** 服务器传回完整时段优先的默认顺序。 */
 const history:HeatHistory={enabled:false,pending:1,watched:all.map(/* 全部加入观察。 */r=>r.item),windows:{'1':all},rising_windows:{'1':all}};
 render(<HeatTrends history={history} priorityItems={new Set(full.map(/* 完整样本均待发布。 */r=>r.item))} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 expect(screen.queryByText(short.title)).toBeNull();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getAllByRole('link')[3].textContent?.trim()).toBe(short.title);
 expect(screen.getAllByRole('listitem')[3].textContent).toContain('短期变化');
 expect(screen.getAllByRole('listitem')[3].textContent).toContain('+9');
 expect(screen.queryByText(/完整跨度优先/)).toBeNull();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.queryByText(short.title)).toBeNull();
 expect(screen.getByText(/完整跨度优先/)).toBeTruthy();
});

/** 主指标可以切换，缺失值及跨窗口记录必须在负增长之后。 */
it('观察按当前指标保留零增长、负增长及无有效基线的商品',()=>{
 /** 过长跨度的正数无法用于日榜，缺失与零值也要区分。 */
 const rows=[undefined,900,0,-2,4].map(/* 想要和收藏故意使用不同的增长顺序。 */(delta,i)=>{
  /** 超过窗口上限的样本仅在足够长的窗口有效。 */
  const sample=row(730000+i,8-i);
  return {...sample,change:{...sample.change,collect_count:delta==null?undefined:{delta,from:1700000000-(i===1?172800:43200),to:1700000000}}};
 });
 /** 优先展示的导入商品不能将有效读数挤到缺失读数之后。 */
 const history:HeatHistory={enabled:false,metric:'collect_count',watched:rows.map(/* 全部已观察。 */r=>r.item),windows:{'1':rows,'3':rows}};
 render(<HeatTrends history={history} priorityItems={new Set([rows[0].item])} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getAllByRole('link').map(/* 以可见商品名核对顺序。 */a=>a.textContent?.trim())).toEqual([4,2,3,0,1].map(/* 输入行索引。 */i=>rows[i].title));
 expect(screen.queryByText('+900')).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'近 3 天'}));
 expect(screen.getAllByRole('link')[0].textContent?.trim()).toBe(rows[1].title);
});

/** 共享元数据只按商品 ID 关联，不能借用日窗口的净增和排名。 */
it('数据量大时三天、七天、入库累计和重点观察仍使用对应窗口',()=>{
 /** 日窗口的顺序和增长与其他窗口不同。 */
 const first=row(800021,98),second=row(800022,99);
 /** 三天窗口只有第二条有增长，七天窗口只有第一条有增长。 */
 const history:HeatHistory={enabled:true,watched:[first.item,second.item],windows:{'1':[first,second]},
  history_ids:{'1':[first.item,second.item],'3':[second.item,first.item],'7':[first.item,second.item],entry:[second.item]},
  window_rows:{'3':[{item:second.item,change:row(800022,11).change},{item:first.item,change:{}}],
   '7':[{item:first.item,change:row(800021,43).change},{item:second.item,change:{}}]},
  entry_rows:[{item:second.item,change:{want_count:{delta:59,from:1700000000,to:1700100000}}}]};
 render(<HeatTrends history={history} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 fireEvent.click(screen.getByRole('button',{name:'近 3 天'}));
 expect(screen.getAllByRole('link')[0].textContent?.trim()).toBe(second.title);
 expect(screen.getByText('+11')).toBeTruthy();
 expect(screen.queryByText('+98')).toBeNull();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getAllByRole('link')[0].textContent?.trim()).toBe(second.title);
 fireEvent.click(screen.getByRole('button',{name:'近 7 天'}));
 expect(screen.getAllByRole('link')[0].textContent?.trim()).toBe(first.title);
 expect(screen.getByText('+43')).toBeTruthy();
 expect(screen.queryByText('+99')).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'入库至今'}));
 expect(screen.getByText('+59')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'近 24 小时'}));
 expect(screen.getByText('+98')).toBeTruthy();
});

/** 复用真实分项结构，校验商品 ID、时段与显示模式共同决定是否有说明。 */
it('未发布筛选保留探索标记，分数不会串到其他窗口或重点观察',()=>{
 /** 已发布商品排在未发布商品前面。 */
 const first=row(870001,15),second=row(870002,6);
 /** 三天快照缺省日窗口评分时不得回退到一天分数。 */
 const history:HeatHistory={enabled:true,watched:[second.item],windows:{'1':[first,second],'3':[second]},
  history_ids:{'1':[first.item,second.item],'3':[second.item]},metric:'want_count',
  growth_scores:{'1':{[first.item]:{total:18.2,peak:15,points:[18.2,0,0,0,0]},
   [second.item]:{total:25.1,points:[13.2,0,0,3.6,8.3],peak:15,explore:true}}},
  growth_evidence:{[second.item]:{topic:'学习课件',new:true,verified:false,measured:1,sellers:1,rising:1,paired:0,faster:0,paid:3,sold:1,tested:2}}};
 render(<HeatTrends history={history} publishedItems={new Set([first.item])} busy={false} onWatch={vi.fn()} onPause={vi.fn()} onReview={vi.fn()}/>);
 fireEvent.click(screen.getByLabelText('仅看未发布'));
 /** 未发布筛选后只剩一个商品，仍保留后端探索原因。 */
 const detail=screen.getByRole('button',{name:/选品评分/});
 expect(detail.textContent).toContain('25.1');
 expect(detail.textContent).toContain('新品探索');
 expect(detail.textContent).toContain('同类有成交');
 expect(detail.textContent).not.toContain('新方向');
 expect(detail.getAttribute('aria-expanded')).toBe('false');
 fireEvent.click(detail);
 expect(detail.getAttribute('aria-expanded')).toBe('true');
 expect(screen.getByText(/近 30 天同类 3 单/)).toBeTruthy();
 expect(screen.getByText('8.3 / 15')).toBeTruthy();
 expect(screen.getByText(/新品探索让这件商品提前/)).toBeTruthy();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.queryByText(/选品评分|提前展示/)).toBeNull();
 expect(screen.getByText(/按想要净增从高到低排列/)).toBeTruthy();
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 fireEvent.click(screen.getByText('近 3 天'));
 expect(screen.queryByText(/选品评分/)).toBeNull();
 fireEvent.click(screen.getByText('近 24 小时'));
 expect(screen.getByRole('button',{name:/选品评分/}).getAttribute('aria-expanded')).toBe('false');
});

/** 旧响应、零净增、过期累计、收藏和浏览不能误用近期的成交及多卖家分数。 */
it('只给有效的正向想要增量展示本时段的评分',()=>{
 /** 同一来源在不同窗口的时效性相互独立。 */
 const product={...row(870003,9),collected_at:1699913600},flat=row(870004,0);
 /** 两个窗口故意共用原始数据来检查说明的隔离。 */
 const history:HeatHistory={enabled:true,watched:[],windows:{'1':[product,flat]},entry_rows:[product],
  history_ids:{'1':[flat.item,product.item],entry:[product.item]},
  growth_scores:{'1':{[product.item]:{total:21,peak:10,points:[15,2,4,0,0]},[flat.item]:{total:1,peak:10,points:[1,0,0,0,0]}},
   entry:{[product.item]:{total:15,peak:10,points:[15,0,0,0,0],stale:true}}},
  growth_evidence:{[product.item]:{topic:'同类样本',sellers:4,measured:3,rising:2,verified:true,new:false,paired:0,faster:0,tested:0,sold:0,paid:0}}};
 /** 切换指标沿用同一页面状态。 */
 const props={busy:false,onWatch:vi.fn(),onPause:vi.fn(),onReview:vi.fn()};
 /** 验证用户主动切换的统计指标。 */
 const {rerender}=render(<HeatTrends {...props} history={history}/>);
 fireEvent.click(screen.getByRole('button',{name:/选品评分.*多卖家验证/}));
 expect(screen.getByText(/3 家中有 2 家同步升温/)).toBeTruthy();
 fireEvent.click(screen.getByText('入库至今'));
 fireEvent.click(screen.getByRole('button',{name:/选品评分.*仅需求分/}));
 expect(screen.getByText(/最近读数超过/)).toBeTruthy();
 expect(screen.queryByText(/同步升温/)).toBeNull();
 for(const metric /* 分别检查收藏和浏览的实测排序。 */ of ['collect_count','browse_count'] as const){
  rerender(<HeatTrends {...props} history={{...history,metric}}/>);
  expect(screen.queryByText(/选品评分/)).toBeNull();
 }
});
