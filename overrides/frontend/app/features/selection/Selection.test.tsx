// @vitest-environment jsdom
import {act, cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {beforeEach, expect, it, vi} from 'vitest';
import Selection from './Selection';
import {getItemPublishBatch,previewItemPublishBatch,retryFailedItemPublishBatch,startItemPublishBatch} from '../items/api';

const api = vi.hoisted(()=>({get:vi.fn(),post:vi.fn()}));
vi.mock('../../../shared/api-contract/client',()=>({
 contractClient:{GET:api.get, POST:api.post},
 runContractRequest:(execute:(signal:AbortSignal)=>Promise<unknown>)=>execute(new AbortController().signal)
}));
vi.mock('../accounts/api',()=>({getAccountDetails:async()=>[{id:'123',nickname:'测试账号'},{id:'456',nickname:'另一账号'}]}));
vi.mock('../../../shared/accounts/accountOrder',async importOriginal=>({
 ...await importOriginal<typeof import('../../../shared/accounts/accountOrder')>(),getAccountOrder:vi.fn(async()=>[] as string[])
}));
vi.mock('../items/api',()=>({getItemPublishBatch:vi.fn(),previewItemPublishBatch:vi.fn(),startItemPublishBatch:vi.fn(),retryFailedItemPublishBatch:vi.fn()}));

beforeEach(/* 每个场景独立核对发布调用次数，避免前一场景的调用污染断言。 */()=>vi.clearAllMocks());

/** 当前复查支持暂停，请求期间防重复提交，失败后可重试。 */
it.each([true,false])('复查运行中暂停，保存成功为 %s',/* 保存结果决定是否更新服务端快照。 */async success=>{
 cleanup();api.post.mockReset();
 /** 用未完成请求验证按钮在提交期间禁用。 */
 let finish:()=>void=()=>{};
 /** 暂停标记属于服务端，失败时保持原值。 */
 let pauseRequested=false;
 /** 本测试的后台复查持续运行，避免与页面请求状态混淆。 */
 const job={id:1,kind:'review_heat',state:'running',message:'正在复查',created:1700000000};
 api.get.mockImplementation(/* 每次刷新继续返回同一后台任务及已保存的暂停标记。 */async()=>({
  options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[job],
  active_manual:job,active_job:job,ranked:[],imports:[],listings:[],
  heat_history:{enabled:true,watched:[],review_count:1,windows:{'1':[]},review:{...job,pause_requested:pauseRequested}},
 }));
 api.post.mockImplementation(/* 暂停请求手动完成，失败走页面既有错误提示。 */()=>new Promise((resolve,reject)=>{
  finish=/* 仅成功时持久更新暂停标记。 */()=>{if(success){pauseRequested=true;resolve({})}else reject(new Error('暂停请求失败'))};
 }));
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近期升温'}));
 /** 暂停在后台复查运行期间开放。 */
 const pause=screen.getByRole('button',{name:'暂停复查'}) as HTMLButtonElement;
 expect(pause.disabled).toBe(false);
 expect((screen.getByRole('button',{name:'复查进行中…'}) as HTMLButtonElement).disabled).toBe(true);
 fireEvent.click(pause);
 expect(pause.disabled).toBe(true);
 fireEvent.click(pause);
 expect(api.post).toHaveBeenCalledTimes(1);
 expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'heat_pause'}}));
 await act(/* 完成保存并等待页面刷新或错误状态恢复。 */async()=>finish());
 expect((screen.getByRole('button',{name:success?'正在暂停…':'暂停复查'}) as HTMLButtonElement).disabled).toBe(success);
 expect((screen.getByRole('button',{name:'复查进行中…'}) as HTMLButtonElement).disabled).toBe(true);
 if(!success)expect(screen.getByText('暂停请求失败')).toBeTruthy();
 cleanup();
});

/** 同一复查跨批次或结束时更新已显示的历史，空转轮询复用当前页。 */
it('历史页跟随同一复查的进度与终态显示新指标',async()=>{
 cleanup();api.post.mockReset();
 /** 固定提交时间，只有复查阶段与批次进度可以触发归档重读。 */
 const job={id:37,kind:'review_heat',state:'running',created:1700000000,message:'已提交 5 件'};
 /** 累计想要随新批次持久化，模拟三次独立的页面读数。 */
 let wants=11;
 api.get.mockImplementation(/* 每次轮询复制当前阶段，结束时清空在途任务。 */async()=>({
  options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[{...job}],
  active_job:job.state==='running'?{...job}:null,history_total:1,ranked:[],imports:[],listings:[],
  heat_history:{enabled:true,watched:[],windows:{},review:{...job}},
 }));
 api.post.mockImplementation(/* 同一历史条目在归档页重新加载后反映当前累计值。 */async()=>({
  items:[{item_id:'120000',title:'历史商品',want_count:wants}],page:1,pages:1,total:1,
 }));
 vi.useFakeTimers();
 try{
  await act(/* 挂载后等待首次服务端状态到达。 */async()=>{render(<Selection/>)});
  await act(/* 打开历史列表，保持页签直到复查结束。 */async()=>{fireEvent.click(screen.getByRole('button',{name:'历史采集 1'}))});
  expect(screen.getByText('想要 11')).toBeTruthy();
  await act(/* 进度相同的一轮仅轮询页面状态。 */async()=>{await vi.advanceTimersByTimeAsync(2500)});
  expect(api.post).toHaveBeenCalledTimes(1);
  job.message='已提交 10 件';wants=12;
  await act(/* 同任务运行中新批次应自动重读。 */async()=>{await vi.advanceTimersByTimeAsync(2500)});
  expect(screen.getByText('想要 12')).toBeTruthy();
  job.state='done';wants=13;
  await act(/* 只有状态变化时也应显示最终已落库指标。 */async()=>{await vi.advanceTimersByTimeAsync(2500)});
  expect(screen.getByText('想要 13')).toBeTruthy();
  expect(api.post).toHaveBeenCalledTimes(3);
 }finally{cleanup();vi.useRealTimers()}
});

/** 空闲快照沿用服务端商品数量，暂停置灰且复查入口开放。 */
it('空闲时不能暂停，有历史商品时可以复查',async()=>{
 cleanup();
 api.get.mockResolvedValue({options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},
  schedules:[],jobs:[],active_manual:null,active_job:null,ranked:[],imports:[],listings:[],
  heat_history:{enabled:true,watched:[],review_count:1,windows:{'1':[]},review:{state:'done',message:'已完成',created:1700000000}}});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近期升温'}));
 expect((screen.getByRole('button',{name:'暂停复查'}) as HTMLButtonElement).disabled).toBe(true);
 expect((screen.getByRole('button',{name:'复查一次'}) as HTMLButtonElement).disabled).toBe(false);
 cleanup();
});

// 服务没有全站来源时显示状态；旧商品和搜索结果不能出现在默认榜。
it('未配置全站来源时直接展示样本榜，策略和排期均无探索方向或搜索词',async()=>{
 cleanup();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const reason='尚未接入可验证的闲鱼全站网盘发货商品榜';
 api.get.mockResolvedValue({options,ranking_source:{available:false,reason},schedules:[],active_manual:null,jobs:[],snapshot:null,ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 expect(await screen.findByRole('heading',{name:/^采集热度榜 \d+$/})).toBeTruthy();
 expect(screen.queryByRole('button',{name:'全站网盘发货热榜'})).toBeNull();
 expect(screen.queryByRole('button',{name:/^采集热度榜 \d+$/})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'已导入 0'}));
 fireEvent.click(screen.getByRole('button',{name:/^采集热度榜 \d+$/}));
 expect(screen.getByRole('heading',{name:/^采集热度榜 \d+$/})).toBeTruthy();
 expect((screen.getByLabelText('最低价（元）') as HTMLInputElement).value).toBe('0.5');
 fireEvent.click(screen.getByRole('button',{name:'定时采集'}));
 fireEvent.click(screen.getByRole('button',{name:'添加定时任务'}));
 expect(screen.getAllByLabelText('热度排序')).toHaveLength(2);
 expect(screen.queryByLabelText('闲鱼搜索词')).toBeNull();
 expect(screen.queryByText('探索方向')).toBeNull();
 expect(screen.queryByRole('button',{name:'立即选品'})).toBeNull();
});

it('在策略中展开定时任务，在分享导入中解析链接',async()=>{
 cleanup();
 const options={category:'设计素材',topics:['设计素材'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,
  active_manual:null,snapshot:null,ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 const schedule=await screen.findByRole('button',{name:'定时采集'});
 expect(schedule.getAttribute('aria-expanded')).toBe('false');
 expect(screen.queryByRole('button',{name:'添加定时任务'})).toBeNull();
 expect(screen.queryByRole('button',{name:'解析商品'})).toBeNull();
 fireEvent.click(schedule);
 fireEvent.click(screen.getByRole('button',{name:'添加定时任务'}));
 expect(screen.getByRole('group',{name:'定时任务设置'})).toBeTruthy();
 fireEvent.click(schedule);
 fireEvent.click(screen.getByRole('button',{name:'已导入 0'}));
 const input=screen.getByLabelText('闲鱼商品链接或分享文本');
 const text='https://www.goofish.com/item?id=1234567';
 fireEvent.change(input,{target:{value:text}});
 fireEvent.submit(input.closest('form')!);
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'import',text,account:'123'}})));
 fireEvent.click(screen.getByRole('button',{name:'历史采集 0'}));
 expect(screen.queryByRole('button',{name:'解析商品'})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:/^采集热度榜 \d+$/}));
 fireEvent.click(screen.getByRole('button',{name:'定时采集'}));
 expect(screen.getByRole('group',{name:'定时任务设置'})).toBeTruthy();
});

// 同一来源跨视图保留发布关联，目标账号变化后允许独立发布。
it('历史可直接观察，升温可发布，各视图按目标账号统一展示已发布及闲鱼链接',/* 覆盖跨视图和切换账号后的完整发布状态转换。 */async()=>{
 cleanup();api.post.mockReset();
 vi.mocked(previewItemPublishBatch).mockReset();
 vi.mocked(getItemPublishBatch).mockReset();
 vi.mocked(startItemPublishBatch).mockReset();
 /** 同一来源同时存在于采集榜、历史、导入与升温视图。 */
 const product={item_id:'700001',title:'统一资源',description:'百度网盘发货',images:['/fixture.png'],price:'1',seller:'卖家',url:'/item',seller_url:'/seller',file_evidence:'百度网盘',want_count:120,collect_count:0,browse_count:1234,collected_at:1700000000,detail_checked_at:1700086400};
 /** 目标账号分别绑定自己的闲鱼商品，切换账号时不串用。 */
 const published={item:product.item_id,target:'123',batch:'published_123',status:'completed',row_status:'success',target_item:'800001'};
 /** 新目标账号完成发布后返回自己的商品链接。 */
 const second={...published,target:'456',batch:'preview_456',target_item:'800002'};
 /** 服务端快照保留真实正增长，与全量观察关系相互独立。 */
 const board={options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[],history_total:1,ranked:[],imports:[product],listings:[published],
  sample_board:{total:1,checked:1,eligible:1,missing:0,items:[product]},
  heat_history:{enabled:false,watched:[] as string[],directions:{ranked:[{items:[{item:product.item_id,delta:2}]}]},windows:{'1':[{item:product.item_id,title:product.title,at:1700000000,samples:2,available:true,counts:{want_count:120},change:{want_count:{delta:2,from:1699913600,to:1700000000}},rising_sellers:1}]}}};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(/* 本地接口路径固定，按动作生成对应业务响应。 */async(_path,{body})=>{
  if(body.action==='sample_history')return {items:[{...product,at:1700000000,source:'采集'}],page:1,pages:1,total:1};
  if(body.action==='heat_watch'){api.get.mockResolvedValue({...board,heat_history:{...board.heat_history,watched:[product.item_id]}});return {ok:true}}
  if(body.action==='material_product')return {product};
  if(body.action==='bind')return {batch:'preview_456'};
  throw Error('Unexpected action '+body.action);
 });
 render(<Selection/>);
 expect(await screen.findByText('已发布')).toBeTruthy();
 expect(screen.getByRole('link',{name:'查看闲鱼商品'}).getAttribute('href')).toContain('800001');
 expect(screen.queryByRole('button',{name:'一键发布'})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'历史采集 1'}));
 await screen.findByText('统一资源');
 expect(screen.getByText('已发布')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'加入观察'}));
 expect((await screen.findByRole('button',{name:'移出观察'})).className).toContain('text-red-400');
 expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'heat_watch',item:product.item_id,selected:true}}));
 fireEvent.click(screen.getByRole('button',{name:'近期升温'}));
 expect(screen.getByText('已发布')).toBeTruthy();
 expect(screen.queryByRole('button',{name:'一键发布'})).toBeNull();
 fireEvent.change(screen.getByRole('combobox',{name:'发布到'}),{target:{value:'456'}});
 vi.mocked(previewItemPublishBatch).mockResolvedValue({preview_id:'preview_456',valid:1,rows:[]} as unknown as Awaited<ReturnType<typeof previewItemPublishBatch>>);
 vi.mocked(getItemPublishBatch).mockResolvedValue({id:'preview_456',status:'preview',rows:[{cookie_id:'456',status:'pending'}]} as Awaited<ReturnType<typeof getItemPublishBatch>>);
 vi.mocked(startItemPublishBatch).mockImplementation(/* 发布操作始终使用当前目标账号的原预检批次。 */async()=>{api.get.mockResolvedValue({...board,listings:[published,second]});return {} as Awaited<ReturnType<typeof startItemPublishBatch>>});
 fireEvent.click(screen.getByRole('button',{name:'一键发布'}));
 await waitFor(/* 新发布完成后切换为状态及新目标账号的闲鱼链接。 */()=>expect(screen.getByRole('link',{name:'查看闲鱼商品'}).getAttribute('href')).toContain('800002'));
 expect(previewItemPublishBatch).toHaveBeenCalledWith(expect.objectContaining({defaultCookieId:'456'}));
 expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'bind',item:product.item_id,target:'456',batch:'preview_456',source:'trends',rank:1}}));
 expect(startItemPublishBatch).toHaveBeenCalledWith('preview_456');
 expect(screen.getByText('已发布')).toBeTruthy();
 expect(screen.queryByRole('button',{name:'一键发布'})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'已导入 1'}));
 expect(screen.getByLabelText('第 1 条').textContent).toBe('1');
 expect(screen.getByText('想要 120')).toBeTruthy();
 expect(screen.getByText('收藏 0')).toBeTruthy();
 expect(screen.getByText('浏览 1,234')).toBeTruthy();
 expect(screen.getByText('2023-11-15 06:13:20')).toBeTruthy();
 expect(screen.getByText('已发布')).toBeTruthy();
 expect(screen.getByRole('link',{name:'查看闲鱼商品'}).getAttribute('href')).toContain('800002');
 fireEvent.click(screen.getByRole('button',{name:'采集热度榜 1'}));
 expect(screen.getByText('已发布')).toBeTruthy();
 cleanup();
});


it('历史采集展示固定首次入库时间，最新观测不会替换它',async()=>{
 cleanup();api.post.mockReset();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,schedules:[],jobs:[],history_total:1,ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({items:[{item_id:'100001',title:'历史图纸',price:'1',want_count:11,source:'采集',file_evidence:'网盘发货',collected_at:Date.parse('2026-03-06T16:01:03Z')/1000,at:Date.parse('2026-03-07T16:01:03Z')/1000}],page:1,pages:1,total:1});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'历史采集 1'}));
 expect(await screen.findByText('历史图纸')).toBeTruthy();
 expect(screen.getByText('2026-03-07 00:01:03').tagName).toBe('STRONG');
 expect(screen.getByText(/想要 11/)).toBeTruthy();
});


it('区分上传失败、结果未知与已发布，重试使用原批次',async()=>{
 cleanup();
 const options={topics:['学习资料'],minimum:'0',maximum:'5',keyword:'',sort:'want_count',weekdays:[],at:'09:00'};
 const product={item_id:'1234567',title:'图解 PDF',images:[],price:'1',seller:'卖家',seller_url:'/',url:'/'};
 const listing={item:product.item_id,target:'123',batch:'batch_old',status:'failed',row_status:'failed',failure_kind:'publish',error_message:'上传图片名称过长'};
 const board={options,topic_queries:{},schedules:[],categories:options.topics,jobs:[],ranked:[product],imports:[],listings:[listing]};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(async(_path,{body})=>body.action==='material_product'?{product}:{items:[{...product,at:1700000000,source:'采集',file_evidence:'网盘发货'}],page:1,pages:1,total:1});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'历史采集 1'}));
 expect(await screen.findByText('发布失败 · 上传图片名称过长')).toBeTruthy();
 const target=screen.getByRole('combobox',{name:'发布到'});
 fireEvent.change(target,{target:{value:'456'}});
 expect(screen.getByRole('button',{name:'一键发布'})).toBeTruthy();
 expect(screen.queryByText(/上传图片名称过长/)).toBeNull();
 fireEvent.change(target,{target:{value:'123'}});
 expect(getItemPublishBatch).not.toHaveBeenCalled();
 vi.mocked(getItemPublishBatch).mockResolvedValue({id:'batch_old',status:'failed',retryable:1,rows:[{cookie_id:'123',status:'failed'}]} as Awaited<ReturnType<typeof getItemPublishBatch>>);
 api.get.mockResolvedValue({...board,listings:[{...listing,failure_kind:'uncertain_remote',error_message:'请核对闲鱼商品列表'}]});
 fireEvent.click(screen.getByRole('button',{name:'重试发布'}));
 await waitFor(()=>expect(retryFailedItemPublishBatch).toHaveBeenCalledWith('batch_old'));
 expect(await screen.findByText('发布失败 · 请核对闲鱼商品列表')).toBeTruthy();
 expect(screen.queryByRole('button',{name:'重试发布'})).toBeNull();
 api.get.mockResolvedValue({...board,listings:[{...listing,status:'completed',row_status:'success',target_item:'9876543'}]});
 fireEvent.click(screen.getByRole('button',{name:'刷新状态'}));
 expect((await screen.findByRole('link',{name:'查看闲鱼商品'})).getAttribute('href')).toContain('9876543');
 expect(previewItemPublishBatch).not.toHaveBeenCalled();
 expect(startItemPublishBatch).not.toHaveBeenCalled();
});


it('删除分享导入仅传来源 ID，取消时保留，成功后刷新计数',async()=>{
 cleanup();
 api.post.mockReset();
 const topics=['电子书'];
 const options={category:'电子书',topics,keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const product={item_id:'111111111111',title:'手工图解',images:[],price:'1.00',seller:'测试卖家',url:'https://www.goofish.com',seller_url:'https://www.goofish.com'};
 const listing={item:product.item_id,target:'123',batch:'test',status:'completed',row_status:'success',target_item:'222222222222'};
 const board={options,categories:topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,active_manual:null,snapshot:null,ranked:[product],imports:[product],listings:[listing]};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(async()=>{api.get.mockResolvedValue({...board,imports:[]});return {}});
 const confirm=vi.spyOn(window,'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
 try{
  render(<Selection/>);
  const imports=await screen.findByRole('button',{name:'已导入 1'});
  expect(screen.queryByRole('button',{name:'删除'})).toBeNull();
  fireEvent.click(imports);
  const remove=screen.getByRole('button',{name:'删除'});
  fireEvent.click(remove);expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(remove);
  await screen.findByRole('button',{name:'已导入 0'});
  expect(screen.getByText('还没有导入商品')).toBeTruthy();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/api/v1/selection',
   expect.objectContaining({body:{action:'delete_import',item:product.item_id}}));
  api.post.mockResolvedValue({items:[{...product,at:1700000000,source:'采集',file_evidence:'网盘发货'}],page:1,pages:1,total:1});
  fireEvent.click(screen.getByRole('button',{name:'历史采集 1'}));
  expect(await screen.findByText('查看闲鱼商品')).toBeTruthy();
 }finally{confirm.mockRestore()}
});


it('按窗口查看净增，缺失指标保留为空，允许对观察商品发起复查',async()=>{
 cleanup();
 const options={category:'设计',topics:['设计'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const row={item:'100001',title:'婚礼 PPT 模板',seller:'模板店',counts:{want_count:32},available:true,samples:2,at:200000,
  change:{want_count:{delta:12,from:113600,to:200000}},rising_sellers:1};
 api.get.mockResolvedValue({options,topic_queries:{设计:'模板'},schedules:[],categories:['设计'],jobs:[],manual_search:null,active_manual:null,
  ranked:[],snapshot:null,imports:[],listings:[],heat_history:{enabled:true,watched:['100001'],windows:{'1':[row],'3':[{...row,change:{}}],'7':[]}}});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近期升温'}));
 expect(screen.getByText('+12')).toBeTruthy();
 expect(screen.getAllByText('未采到')).toHaveLength(2);
 fireEvent.click(screen.getByRole('button',{name:'近 3 天'}));
 expect(screen.queryByText('+12')).toBeNull();
 expect(screen.getByText(/暂无符合采集条件的历史商品或已导入商品/)).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'复查一次'}));
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'heat_review',account:'123'}})));
});


/** 旧服务仍返回分组数据时，主导航只展示可直接使用的商品列表。 */
it('收到旧资料方向数据也直接切换商品列表，不请求试卖统计',async()=>{
 cleanup();api.post.mockReset();
 /** 保留旧响应的分析数据，验证新版页面能直接使用相同的快照。 */
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 /** 遗留字段不应产生额外菜单或统计调用。 */
 const directions={ranked:[{name:'旧资料方向',items:[]}],leads:[]};
 api.get.mockResolvedValue({options,schedules:[],jobs:[],ranked:[],imports:[],listings:[],
  heat_history:{enabled:false,watched:[],windows:{'1':[]},directions}});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近期升温'}));
 expect(screen.getByRole('button',{name:'复查一次'})).toBeTruthy();
 expect(screen.queryByText(/更多分析|资料方向|试卖/)).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'已导入 0'}));
 expect(screen.getByText('还没有导入商品')).toBeTruthy();
 expect(screen.queryByText(/更多分析|资料方向|试卖/)).toBeNull();
 expect(api.post).not.toHaveBeenCalled();
});

// 验证有来源时打开页面直接展示排名、来源和采集时间。
it('全量快照到达后展示真实排名，缺指标时收起商品列表',async()=>{
 cleanup();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const item={item_id:'100001',title:'样例网盘图纸',price:'2',url:'/',images:[],seller:'样例卖家',seller_url:'/',want_count:20};
 const source={available:true,source_url:'https://example.org/catalog',total:200,as_of:1700000000,eligible:1,missing:0,items:[item],reason:''};
 const data={options,ranking_source:source,schedules:[],active_manual:null,jobs:[],snapshot:null,ranked:[],imports:[],listings:[]};
 api.get.mockResolvedValue(data);
 render(<Selection/>);
 expect(await screen.findByLabelText('第 1 条')).toBeTruthy();
 expect(screen.getByText('样例网盘图纸')).toBeTruthy();
 expect(screen.getByRole('link',{name:'数据来源'}).getAttribute('href')).toBe(source.source_url);
 fireEvent.click(screen.getByRole('button',{name:/^采集热度榜 \d+$/}));
 fireEvent.click(screen.getByRole('button',{name:'全站网盘发货热榜'}));
 expect(screen.getByText('样例网盘图纸')).toBeTruthy();
 // 当前全站视图因策略刷新变为空榜时，同一次渲染回到已有样本。
 const sampleItem={...item,title:'已有采集样本'};
 api.get.mockResolvedValue({...data,ranking_source:{...source,items:[],missing:1,reason:'缺少排序指标'},
  sample_board:{...options,total:1,checked:1,eligible:1,missing:0,items:[sampleItem]}});
 api.post.mockResolvedValue({});
 fireEvent.click(screen.getByRole('button',{name:'保存默认策略'}));
 expect(await screen.findByRole('heading',{name:/^采集热度榜 \d+$/})).toBeTruthy();
 expect(screen.getByText('已有采集样本')).toBeTruthy();
 expect(screen.queryByRole('button',{name:'全站网盘发货热榜'})).toBeNull();
 expect(screen.queryByText('样例网盘图纸')).toBeNull();
});

// 验证没有全站快照时按真实样本展示，手动采集携带当前策略。
it('样本榜使用实际覆盖件数，并可在没有完整来源时采集',async()=>{
 cleanup();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const item={item_id:'100001',title:'已核验的网盘图纸',price:'2',url:'/',images:[],seller:'测试卖家',seller_url:'/',want_count:20};
 const sample={...options,total:23,checked:6,eligible:2,missing:1,captured:1700000000,collection_counts:{homepage:31,candidates:6,details:6,ranked:1},items:[item]};
 api.get.mockResolvedValue({options,sample_board:sample,ranking_source:{available:false,reason:'未接入'},schedules:[],jobs:[],ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 expect(await screen.findByText('已核验的网盘图纸')).toBeTruthy();
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('多来源获取 31 件');
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('已筛选详情 6 件');
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('新增入榜 1 件');
 expect(screen.queryByText(/件缺少想要数据/)).toBeNull();
 await waitFor(/* 等待当前账号就绪，避免点击禁用按钮。 */()=>expect((screen.getByRole('button',{name:'立即采集'}) as HTMLButtonElement).disabled).toBe(false));
 fireEvent.click(screen.getByRole('button',{name:'立即采集'}));
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'sample',options,account:'123'}})));
});

// 翻页只查询已有记录，末页保留全局名次，分享入口可直接聚焦粘贴框。
it('全部样本可翻页，末页和上一页边界正确，顶部分享导入可直接操作',async()=>{
 cleanup();api.post.mockReset();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const makeItems=(start:number,length:number)=>Array.from({length},(_,index)=>({
  item_id:String(100000+start+index),title:'分页图纸 '+(start+index),price:'2',url:'/',images:[],seller:'测试卖家',seller_url:'/',want_count:100-start-index,
 }));
 const sample={...options,total:281,checked:101,eligible:48,missing:0,page:1,page_size:10,pages:5,items:makeItems(1,10)};
 const data={options,sample_board:sample,ranking_source:{available:false,reason:'未接入'},schedules:[],jobs:[],ranked:[],imports:[],listings:[]};
 api.get.mockResolvedValue(data);
 api.post.mockImplementation(async(_path,{body})=>({...data,sample_board:{...sample,page:body.page,items:makeItems((body.page-1)*10+1,body.page===5?8:10)}}));
 render(<Selection/>);
 expect(await screen.findByText('共 48 件 · 每页 10 件')).toBeTruthy();
 expect(screen.getByRole('heading',{name:'采集热度榜 48'})).toBeTruthy();
 expect((screen.getByRole('button',{name:'上一页'}) as HTMLButtonElement).disabled).toBe(true);
 for(let page=2;page<=5;page++){
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));
  await screen.findByText('第 '+page+' / 5 页');
  await waitFor(()=>expect((screen.getByRole('button',{name:'上一页'}) as HTMLButtonElement).disabled).toBe(false));
 }
 expect(screen.getAllByLabelText(/第 \d+ 条/)).toHaveLength(8);
 expect(screen.getByLabelText('第 48 条')).toBeTruthy();
 expect(screen.queryByLabelText('第 1 条')).toBeNull();
 expect((screen.getByRole('button',{name:'下一页'}) as HTMLButtonElement).disabled).toBe(true);
 fireEvent.click(screen.getByRole('button',{name:'上一页'}));
 await screen.findByText('第 4 / 5 页');
 await waitFor(()=>expect((screen.getByRole('button',{name:'下一页'}) as HTMLButtonElement).disabled).toBe(false));
 expect(api.post.mock.calls.every(([,request])=>request.body.action==='sample_page')).toBe(true);
 fireEvent.click(screen.getByRole('button',{name:'分享导入'}));
 expect(document.activeElement).toBe(screen.getByLabelText('闲鱼商品链接或分享文本'));
 expect(screen.getByRole('button',{name:'解析商品'})).toBeTruthy();
});

// 已导入记录翻页使用本地数据，删除末页最后一件后回到现有页面。
it('分享导入列表分页并在删除后修正末页',async()=>{
 cleanup();api.post.mockReset();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const imports=Array.from({length:11},(_,index)=>({item_id:String(100000+index),title:'导入图纸 '+index,price:'2',url:'/',images:[],seller:'测试卖家',seller_url:'/'}));
 const data={options,schedules:[],jobs:[],ranked:[],imports,listings:[]};
 api.get.mockResolvedValue(data);
 api.post.mockImplementation(async()=>{api.get.mockResolvedValue({...data,imports:imports.slice(0,10)});return {}});
 const confirm=vi.spyOn(window,'confirm').mockReturnValue(true);
 try{
  render(<Selection/>);
  fireEvent.click(await screen.findByRole('button',{name:'分享导入'}));
  expect(screen.getAllByRole('button',{name:'删除'})).toHaveLength(10);
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));
  expect(screen.getAllByRole('button',{name:'删除'})).toHaveLength(1);
  expect(screen.getByText('导入图纸 10')).toBeTruthy();
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:'删除'}));
  await screen.findByText('第 1 / 1 页');
  expect(screen.getAllByRole('button',{name:'删除'})).toHaveLength(10);
 }finally{confirm.mockRestore()}
});

it('观察满额仍可加入并由服务端淘汰，历史直接展示商品并分页',async()=>{
 cleanup();api.post.mockReset();
 const watched=Array.from({length:20},(_,i)=>String(110000+i));
 const row=(id:string)=>({item:id,title:'重点 '+id,counts:{want_count:12},available:true,samples:1,at:1700000000,change:{},rising_sellers:0});
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const item={item_id:'120000',title:'图纸样本',images:[],price:'1',seller:'卖家',url:'/',seller_url:'/',file_evidence:'网盘发货'};
 const board={options,schedules:[],jobs:[],history_total:11,ranked:[],imports:[],listings:[],sample_board:{...options,total:1,checked:1,eligible:1,missing:0,items:[item]},heat_history:{enabled:true,watched,windows:{'1':watched.map(row)},rising_windows:{'1':[]}}};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(async(_path,{body})=>({items:[{...item,title:'历史商品 '+body.page,at:1700000000,source:'采集',want_count:11}],page:body.page,pages:2,total:11}));
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'加入观察'}));
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'heat_watch',item:'120000',selected:true}})));
 api.post.mockClear();
 expect(screen.queryByText(/候选名单/)).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'历史采集 11'}));
 expect(await screen.findByText('历史商品 1')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'下一页'}));
 expect(await screen.findByText('历史商品 2')).toBeTruthy();
 expect(api.post.mock.calls.every(([,request])=>request.body.action==='sample_history')).toBe(true);
});

/** 采集与复查期间，导入独立入队且保留当前后台进度。 */
it.each(['review_heat','sample'])('后台 %s 运行时允许提交分享导入',async(/* 正在占用串行浏览器的任务类型。 */kind)=>{
 cleanup();api.post.mockReset();
 /** 后台任务继续运行，导入只进入队列。 */
 const job={id:88,kind,state:'running',message:'已读取 5/46 件',created:1700000000};
 /** 页面快照包括正在运行的任务。 */
 const data={options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[],active_job:job,ranked:[],imports:[],listings:[]};
 api.get.mockResolvedValue(data);
 api.post.mockResolvedValue({ok:true});
 render(<Selection/>);
 /** 分享入口始终可以打开并聚焦输入框。 */
 const share=await screen.findByRole('button',{name:'分享导入'});
 expect((share as HTMLButtonElement).disabled).toBe(false);
 expect((screen.getByRole('button',{name:kind==='review_heat'?'正在复查历史商品…':'正在采集…'}) as HTMLButtonElement).disabled).toBe(true);
 expect(screen.getByText(/已读取 5\/46 件/)).toBeTruthy();
 fireEvent.click(share);
 /** 回车与点击按钮使用同一导入条件。 */
 const input=screen.getByLabelText('闲鱼商品链接或分享文本');
 expect(document.activeElement).toBe(input);
 fireEvent.change(input,{target:{value:'https://www.goofish.com/item?id=100001'}});
 expect((screen.getByRole('button',{name:'解析商品'}) as HTMLButtonElement).disabled).toBe(false);
 fireEvent.submit(input.closest('form')!);
 await waitFor(/* 提交仅创建导入任务，当前后台任务继续显示。 */()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'import',text:'https://www.goofish.com/item?id=100001',account:'123'}})));
 expect(await screen.findByText('分享导入已提交，当前任务完成后优先解析')).toBeTruthy();
 expect((input as HTMLInputElement).value).toBe('');
 cleanup();
});

/** 导入已有名额或平台暂停时，禁止重复创建读取任务。 */
it.each([
 {active_import:{id:99,kind:'import',state:'queued',message:'',created:1700000000}},
 {verification_hold:true},
])('导入排队或平台验证期间保留禁用条件',/* 验证独立导入名额和平台暂停都能阻止重复提交。 */async(/* 服务端返回的阻止提交状态。 */status)=>{
 cleanup();api.post.mockReset();
 api.get.mockResolvedValue({options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[],ranked:[],imports:[],listings:[],...status});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'分享导入'}));
 /** 即使用户粘贴了有效文本，重复或受限任务也不可提交。 */
 const input=screen.getByLabelText('闲鱼商品链接或分享文本');
 fireEvent.change(input,{target:{value:'https://www.goofish.com/item?id=100001'}});
 expect((screen.getByRole('button',{name:'解析商品'}) as HTMLButtonElement).disabled).toBe(true);
 fireEvent.submit(input.closest('form')!);
 expect(api.post).not.toHaveBeenCalled();
 cleanup();
});


it('观察视图净增相同时按当前目标账号优先展示已导入未发布商品，发布完成后更新排序',async()=>{
 cleanup();api.post.mockReset();
 /** 八件来源商品覆盖未导入、旧版成功、行级成功、失败和未完成发布状态。 */
 const products=Array.from({length:8},/* 索引对应服务端观察排名。 */(_,index)=>({item_id:String(900000+index),title:'排序资源 '+index,description:'百度网盘发货',images:['/fixture.png'],price:'1',seller:'卖家',url:'/item',seller_url:'/seller'}));
 /** 每种发布状态都绑定来源商品和目标账号，避免跨账号推断。 */
 const listings=[
  {item:'900001',target:'123',batch:'legacy',status:'completed',target_item:'990001'},
  {item:'900002',target:'123',batch:'failed',status:'completed',row_status:'failed',target_item:'990002'},
  {item:'900003',target:'123',batch:'row-success',status:'running',row_status:'success',target_item:'990003'},
  {item:'900004',target:'123',batch:'preview',status:'preview'},
  {item:'900005',target:'123',batch:'no-id',status:'completed',row_status:'success'},
  {item:'900007',target:'123',batch:'pending-row',status:'completed',row_status:'pending',target_item:'990007'},
  {item:'900002',target:'456',batch:'other-success',status:'completed',row_status:'success',target_item:'880002'},
 ];
 /** 除首件外均已导入，所有商品都属于重点观察。 */
 const board={options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[],ranked:[],imports:products.slice(1),listings,
  heat_history:{enabled:false,watched:products.map(/* 每件商品都有观察关系。 */product=>product.item_id),windows:{'1':products.map(/* 全量快照保持服务端排序。 */product=>({item:product.item_id,title:product.title,at:1700000000,samples:2,available:true,counts:{want_count:10},change:{want_count:{delta:1,from:1699913600,to:1700000000}},rising_sellers:1}))}}};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(/* 发布所需的商品详情与关联均由本地夹具提供。 */async(_path,{body})=>{
  if(body.action==='material_product')return {product:products[6]};
  if(body.action==='bind')return {batch:'new-preview'};
  throw Error('Unexpected action '+body.action);
 });
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近期升温'}));
 /** 当前账号排除两件确认发布的来源，失败、待处理及缺目标 ID 的记录仍可见。 */
 const filter=screen.getByRole('checkbox',{name:'仅看未发布'});
 fireEvent.click(filter);
 expect(screen.getAllByRole('link',{name:/^排序资源/}).map(link=>link.textContent?.trim())).toEqual([0,2,4,5,6,7].map(i=>'排序资源 '+i));
 fireEvent.change(screen.getByRole('combobox',{name:'发布到'}),{target:{value:'456'}});
 expect(screen.getAllByRole('link',{name:/^排序资源/}).map(link=>link.textContent?.trim())).toEqual([0,1,3,4,5,6,7].map(i=>'排序资源 '+i));
 fireEvent.change(screen.getByRole('combobox',{name:'发布到'}),{target:{value:'123'}});
 fireEvent.click(filter);
 fireEvent.click(screen.getByLabelText(/^仅看重点观察/));
 expect(screen.getAllByRole('link',{name:/^排序资源/}).map(/* 只核对来源商品行的排序。 */link=>link.textContent?.trim())).toEqual([2,4,5,6,7,0,1,3].map(/* 已发布与未导入记录保持原有相对顺序。 */index=>'排序资源 '+index));
 fireEvent.change(screen.getByRole('combobox',{name:'发布到'}),{target:{value:'456'}});
 expect(screen.getAllByRole('link',{name:/^排序资源/}).map(/* 另一账号只有第二件来源已发布。 */link=>link.textContent?.trim())).toEqual([1,3,4,5,6,7,0,2].map(/* 新账号的导入待发布记录整体前置。 */index=>'排序资源 '+index));
 fireEvent.change(screen.getByRole('combobox',{name:'发布到'}),{target:{value:'123'}});
 vi.mocked(previewItemPublishBatch).mockResolvedValue({preview_id:'new-preview',valid:1,rows:[]} as unknown as Awaited<ReturnType<typeof previewItemPublishBatch>>);
 vi.mocked(getItemPublishBatch).mockResolvedValue({id:'new-preview',status:'preview',rows:[{cookie_id:'123',status:'pending'}]} as Awaited<ReturnType<typeof getItemPublishBatch>>);
 vi.mocked(startItemPublishBatch).mockImplementation(/* 发布完成后的页面读取确认新关联，再调整观察排序。 */async()=>{
  api.get.mockResolvedValue({...board,listings:[...listings,{item:'900006',target:'123',batch:'new-preview',status:'completed',row_status:'success',target_item:'990006'}]});
  return {} as Awaited<ReturnType<typeof startItemPublishBatch>>;
 });
 /** 待发布来源的正常入口触发既有的预检、绑定和发布流程。 */
 const row=screen.getByRole('link',{name:'排序资源 6'}).closest('li')!;
 fireEvent.click(row.querySelector('button:last-child')!);
 await waitFor(/* 成功后该来源离开优先组，其余组内排名保持稳定。 */()=>expect(screen.getAllByRole('link',{name:/^排序资源/}).map(/* 当前目标账号下的来源顺序。 */link=>link.textContent?.trim())).toEqual([2,4,5,7,0,1,3,6].map(/* 新成功记录归入原排序位置。 */index=>'排序资源 '+index)));
 expect(startItemPublishBatch).toHaveBeenCalledWith('new-preview');
 expect(row.textContent).toContain('已发布');
 cleanup();
});


/** 校验零值与旧版未知值，统计字段均对应服务保存的同一次采集。 */
it.each([
 {name:'全部检查完成',counts:{homepage:31,candidates:28,details:28,ranked:9},texts:['多来源获取 31 件','旧版初筛跳过 3 件','已筛选详情 28 件','新增入榜 9 件']},
 {name:'部分详情未取得',counts:{homepage:31,candidates:28,details:3,ranked:2},texts:['旧版初筛跳过 3 件','已筛选详情 3 件','详情未获取 25 件']},
 {name:'旧版截图中的十七件未读取',counts:{homepage:32,candidates:15,details:15,ranked:2},texts:['多来源获取 32 件','旧版初筛跳过 17 件','已筛选详情 15 件','新增入榜 2 件']},
 {name:'全量详情采集',counts:{homepage:32,candidates:32,details:32,ranked:2},texts:['多来源获取 32 件','已筛选详情 32 件','新增入榜 2 件']},
 {name:'真实空采集',counts:{homepage:0,candidates:0,details:0,ranked:0},texts:['多来源获取 0 件','已筛选详情 0 件','新增入榜 0 件']},
 {name:'旧版未知数量',counts:null,texts:['多来源获取 — 件','已筛选详情 — 件','新增入榜 — 件']},
])('采集数量正确展示 $name',/* counts 为后端同批统计，texts 为页面应展示的具体数量。 */async({counts,texts})=>{
 cleanup();
 /** 价格和排序沿用同批策略，避免当前表单篡改原始数量。 */
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,schedules:[],jobs:[],ranked:[],imports:[],listings:[],sample_board:{...options,total:0,eligible:0,checked:0,missing:0,captured:1700000000,collection_counts:counts,items:[]}});
 render(<Selection/>);
 /** 原始筛选统计允许折行，断言文本不依赖具体屏幕宽度。 */
 const summary=await screen.findByLabelText('本次采集数量');
 for(const /* text 是本场景要求展示的一项真实数量或未知占位。 */ text of texts){
  expect(summary.textContent).toContain(text);
 }
 if(counts&&counts.homepage===counts.candidates)expect(summary.textContent).not.toContain('初筛');
 fireEvent.click(screen.getByRole('button',{name:'已导入 0'}));
 fireEvent.click(screen.getByRole('button',{name:'采集热度榜 0'}));
 expect(screen.getByLabelText('本次采集数量').textContent).toBe(summary.textContent);
});

/** 验证中断仅展示已筛选合格商品，任务信息保持收起。 */
it('遇验证保留已筛选合格商品，仅展示入榜结果',async()=>{
 cleanup();
 /** 本次候选十二件，返回三件详情，其中一件达到入榜条件。 */
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 /** 合格商品来自已返回的详情，不依赖剩余九件读取成功。 */
 const item={item_id:'800000',title:'中断前已筛选的网盘图纸',price:'1',images:[],url:'/',seller:'测试卖家',seller_url:'/',want_count:5};
 /** 中断任务仅汇总已完成筛选与平台验证状态。 */
 const message='已读详情已完成筛选 · 闲鱼要求安全验证';
 api.get.mockResolvedValue({options,schedules:[],jobs:[],ranked:[],imports:[],listings:[],sample_job:{id:67,kind:'sample',state:'partial',created:1700000000,message},sample_board:{...options,total:2,checked:2,eligible:2,missing:1,captured:1700000000,collection_counts:{homepage:32,candidates:12,details:3,ranked:1},items:[item]}});
 render(<Selection/>);
 expect(await screen.findByText(item.title)).toBeTruthy();
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('已筛选详情 3 件');
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('新增入榜 1 件');
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('详情未获取 9 件');
 expect(screen.getByText(message).closest('details')?.open).toBe(false);
 expect(screen.queryByText(/件缺少想要数据/)).toBeNull();
 expect(screen.queryByText(/未入榜/)).toBeNull();
});

/** 暂停结束时只刷新本地状态，移除手动恢复入口并重新开放操作。 */
it('暂停到期自动刷新，无需点击恢复按钮',async()=>{
 cleanup();
 /** 暂停结束时间采用测试时钟，避免真实等待。 */
 const until=Math.floor(Date.now()/1000)+2;
 /** 服务端第一次返回暂停，到期后返回已解除状态。 */
 const base={options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},schedules:[],jobs:[],ranked:[],imports:[],listings:[]};
 api.get.mockResolvedValueOnce({...base,pause:{reason:'闲鱼要求安全验证',until},verification_hold:true}).mockResolvedValue(base);
 vi.useFakeTimers();
 try{
  await act(async()=>{render(<Selection/>)});
  expect(screen.getByText(/到期自动刷新并恢复后续排期/)).toBeTruthy();
  expect(screen.queryByRole('button',{name:'已完成验证，恢复读取'})).toBeNull();
  await act(async()=>{await vi.advanceTimersByTimeAsync(4000)});
  expect(screen.queryByText(/到期自动刷新并恢复后续排期/)).toBeNull();
  expect((screen.getByRole('button',{name:'立即采集'}) as HTMLButtonElement).disabled).toBe(false);
  expect(api.post).not.toHaveBeenCalled();
 }finally{cleanup();vi.useRealTimers()}
});

/** 即使旧缓存中有增长推荐，也只允许本轮商品出现在热度榜。 */
it('仅按本轮采集排名展示及发布，忽略旧版混排数据',async()=>{
 cleanup();api.post.mockReset();
 /** 首次绑定前的页面快照。 */
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 /** 构造一个已确认网盘交付的来源。 */
 const product={item_id:'701010',title:'本地推荐素材',description:'网盘发货',file_evidence:'网盘发货',price:'2',seller:'卖家',seller_url:'/seller',images:['/cover.png'],url:'/item'};
 /** 两个相隔一天的实际观测，缺失数据保留为空。 */
 const trend={score:72.5,wants:12,acceleration:null,views:60,collections:2,streak:1,intent:0.2,total:62,start:1700000000,end:1700086400};
 api.get.mockResolvedValue({options,schedules:[],jobs:[],ranked:[],imports:[],listings:[],
  combined:{page:1,pages:1,total:2,items:[{...product,item_id:'701009',title:'历史商品不应混入'},{...product,trend}]},
  sample_board:{...options,eligible:1,missing:0,items:[product],collection_counts:{homepage:12,candidates:3,details:3,ranked:1}},
  diagnostics:{last:{account:'123',archived:5,recent:4,unavailable:1,delivery:2,price:0,missing:0},accounts:[{account:'123',runs:2,details:4,ranked:1}]}});
 api.post.mockImplementation(/* 用独立请求核对查询和发布归因。 */async(_path,{body})=>{
  if(body.action==='material_product')return {product};
  if(body.action==='bind')return {batch:body.batch};
  throw Error('多余的请求');
 });
 vi.mocked(previewItemPublishBatch).mockResolvedValue({preview_id:'batch_today',valid:1,rows:[]} as unknown as Awaited<ReturnType<typeof previewItemPublishBatch>>);
 vi.mocked(getItemPublishBatch).mockResolvedValue({id:'batch_today',status:'preview',rows:[{cookie_id:'123',status:'pending'}]} as Awaited<ReturnType<typeof getItemPublishBatch>>);
 vi.mocked(startItemPublishBatch).mockResolvedValue({} as Awaited<ReturnType<typeof startItemPublishBatch>>);
 render(<Selection/>);
 expect((await screen.findByLabelText('本次采集数量')).textContent).toContain('近期已筛除 4 件');
 expect(screen.getByText('25.0%')).toBeTruthy();
 expect(api.post).not.toHaveBeenCalled();
 expect(screen.queryByRole('button',{name:'今日推荐'})).toBeNull();
 expect(screen.getByRole('heading',{name:'采集热度榜 1'})).toBeTruthy();
 expect(screen.queryByText(/^(今日早前发现|本轮新增)$/)).toBeNull();
 expect(screen.getByLabelText('本次采集数量').textContent).toContain('新增入榜 1 件');
 expect(screen.queryByText(/想要 \+12 ·/)).toBeNull();
 expect(screen.queryByText('历史商品不应混入')).toBeNull();
 await waitFor(/* 发布按钮在目标账号就绪后才可点击。 */()=>expect((screen.getByRole('button',{name:'一键发布'}) as HTMLButtonElement).disabled).toBe(false));
 fireEvent.click(screen.getByRole('button',{name:'一键发布'}));
 await waitFor(/* 预检后只向当前账号提交一次。 */()=>expect(startItemPublishBatch).toHaveBeenCalledWith('batch_today'));
 expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'bind',item:product.item_id,target:'123',batch:'batch_today',source:'sample',rank:1}}));
});

/** 发布目标在精简后的主列表页签间共享。 */
it('切换发布账号后在近期升温和已导入之间保持选择',/* 精简页签后仍共用同一个目标账号。 */async()=>{
 cleanup();api.post.mockReset();
 api.get.mockResolvedValue({options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},
  schedules:[],jobs:[],ranked:[],imports:[],listings:[],heat_history:{directions:{},watched:[],windows:{}}});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近期升温'}));
 fireEvent.change(screen.getByRole('combobox',{name:'发布到'}),{target:{value:'456'}});
 fireEvent.click(screen.getByRole('button',{name:'已导入 0'}));
 expect((screen.getByRole('combobox',{name:'发布到'}) as HTMLSelectElement).value).toBe('456');
 expect((screen.getByRole('combobox',{name:'采集账号'}) as HTMLSelectElement).value).toBe('456');
 expect(api.post).not.toHaveBeenCalled();
});

/** 删除失败的来源是选品操作，不能触发闲鱼发布、刷新重试或仅取消分享导入。 */
it('结果未知时先确认再从共用选品中删除，更新列表和计数',async()=>{
 cleanup();api.post.mockReset();
 /** 来源在三个视图中共用同一批次。 */
 const item='1234567';
 /** 用户操作时的目标账号、批次及服务器失败状态。 */
 const listing={item,target:'123',batch:'batch_old',status:'failed',row_status:'failed',failure_kind:'uncertain_remote',error_message:'请核对闲鱼商品列表'};
 /** 导入和升温列表的商品共用同一来源。 */
 const product={item_id:item,title:'测试商品',images:[],price:'1',seller:'卖家',url:'/',seller_url:'/'};
 /** 截图中的本地详情已在近期升温出现。 */
 const trend={...product,item,change:{},counts:{},samples:1,available:true,rising_sellers:0,at:1700000000};
 /** 发布失败不改变热度指标或历史计数。 */
 const board={options:{minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},
  schedules:[],jobs:[],history_total:1,ranked:[],imports:[product],listings:[listing],
  heat_history:{enabled:true,watched:[],windows:{'1':[trend]},history_ids:{'1':[item]}}};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(/* 模拟服务端成功移除选品，保留发布记录。 */async()=>{
  api.get.mockResolvedValue({...board,imports:[],history_total:0,heat_history:{...board.heat_history,windows:{'1':[]},history_ids:{'1':[]}}});
  return {ok:true};
 });
 /** 第一次取消，第二次确认。 */
 const confirm=vi.spyOn(window,'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
 try{
  render(<Selection/>);
  fireEvent.click(await screen.findByRole('button',{name:'已导入 1'}));
  expect(await screen.findAllByRole('button',{name:'删除'})).toHaveLength(1);
  fireEvent.click(screen.getByRole('button',{name:'近期升温'}));
  fireEvent.click(await screen.findByRole('button',{name:'删除'}));
  expect(api.post).not.toHaveBeenCalled();
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('所有账号共用'));
  expect(screen.queryByRole('button',{name:'重试发布'})).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'删除'}));
  await screen.findByRole('button',{name:'历史采集 0'});
  expect(screen.getByRole('button',{name:'已导入 0'})).toBeTruthy();
  expect(screen.queryByText('测试商品')).toBeNull();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'remove_failed_product',item,target:'123',batch:'batch_old'}}));
  expect(startItemPublishBatch).not.toHaveBeenCalled();
  expect(retryFailedItemPublishBatch).not.toHaveBeenCalled();
 }finally{confirm.mockRestore();cleanup()}
});
