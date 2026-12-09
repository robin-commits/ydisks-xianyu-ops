// @vitest-environment jsdom
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {expect, it, vi} from 'vitest';
import Selection from './Selection';
import {getItemPublishBatch,previewItemPublishBatch,retryFailedItemPublishBatch,startItemPublishBatch} from '../items/api';

const api = vi.hoisted(()=>({get:vi.fn(),post:vi.fn()}));
vi.mock('../../../shared/api-contract/client',()=>({
 contractClient:{GET:api.get, POST:api.post},
 runContractRequest:(execute:(signal:AbortSignal)=>Promise<unknown>)=>execute(new AbortController().signal)
}));
vi.mock('../accounts/api',()=>({getAccountDetails:async()=>[{id:'123',nickname:'测试账号'},{id:'456',nickname:'另一账号'}]}));
vi.mock('../accounts/accountOrder',()=>({getAccountOrder:async()=>[],sortAccounts:(rows:unknown[])=>rows}));
vi.mock('../items/api',()=>({getItemPublishBatch:vi.fn(),previewItemPublishBatch:vi.fn(),startItemPublishBatch:vi.fn(),retryFailedItemPublishBatch:vi.fn()}));

// 服务没有全站来源时显示状态；旧商品和搜索结果不能出现在默认榜。
it('未配置全站来源时直接展示样本榜，策略和排期均无探索方向或搜索词',async()=>{
 cleanup();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const reason='尚未接入可验证的闲鱼全站网盘发货商品榜';
 api.get.mockResolvedValue({options,ranking_source:{available:false,reason},schedules:[],active_manual:null,jobs:[],snapshot:null,ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 expect(await screen.findByRole('heading',{name:'采集热度榜'})).toBeTruthy();
 expect(screen.queryByRole('button',{name:'全站网盘发货热榜'})).toBeNull();
 expect(screen.queryByRole('button',{name:'采集热度榜'})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'已导入 0'}));
 fireEvent.click(screen.getByRole('button',{name:'采集热度榜'}));
 expect(screen.getByRole('heading',{name:'采集热度榜'})).toBeTruthy();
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
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'import',text}})));
 fireEvent.click(screen.getByRole('button',{name:'历史采集 0'}));
 expect(screen.queryByRole('button',{name:'解析商品'})).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'采集热度榜'}));
 fireEvent.click(screen.getByRole('button',{name:'定时采集'}));
 expect(screen.getByRole('group',{name:'定时任务设置'})).toBeTruthy();
});


it('历史采集展示北京时间，不展示已移除的策略字段',async()=>{
 cleanup();
 const options={category:'学习资料',topics:['学习资料'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const query='PPT 课件、电子手账模板';
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,
  active_manual:null,snapshot:{source:'archive',partial:true,sort:'want_count',captured:Date.parse('2026-03-06T16:01:03Z')/1000,query},
  ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'历史采集 0'}));
 const time=await screen.findByText('2026-03-07 00：01:03 秒');
 expect(time.tagName).toBe('TIME');
 expect(time.classList.contains('font-bold')).toBe(true);
 expect(screen.getByText('选品时间').nextElementSibling).toBe(time);
 expect(time.getAttribute('datetime')).toBe('2026-03-06T16:01:03.000Z');
 expect(screen.queryByText(query)).toBeNull();
 expect(screen.getByText('历史采集 · goofish-cli')).toBeTruthy();
 expect(screen.getByText('部分榜单')).toBeTruthy();
});


it('区分上传失败、结果未知与已发布，重试使用原批次',async()=>{
 cleanup();
 const options={topics:['学习资料'],minimum:'0',maximum:'5',keyword:'',sort:'want_count',weekdays:[],at:'09:00'};
 const product={item_id:'1234567',title:'图解 PDF',images:[],price:'1',seller:'卖家',seller_url:'/',url:'/'};
 const listing={item:product.item_id,target:'123',batch:'batch_old',status:'failed',row_status:'failed',failure_kind:'publish',error_message:'上传图片名称过长'};
 const board={options,topic_queries:{},schedules:[],categories:options.topics,jobs:[],ranked:[product],imports:[],listings:[listing]};
 api.get.mockResolvedValue(board);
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
  fireEvent.click(screen.getByRole('button',{name:'历史采集 1'}));
  expect(screen.getByText('查看闲鱼商品')).toBeTruthy();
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
 expect(screen.getByText(/当前窗口缺少可比样本/)).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'复查一次'}));
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'heat_review'}})));
});


it('从升温方向展开商品和空试卖对比',async()=>{
 cleanup();api.post.mockClear();
 const options={category:'设计',topics:['设计'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const directions={minimum:'0',maximum:'5',ranked:[{name:'拼豆图纸',samples:2,sellers:2,delta:5,
  items:[{item:'100001',title:'拼豆图纸 PDF',price:'2',delta:3,ready:false}]}],leads:[],missing:1};
 api.get.mockResolvedValue({options,topic_queries:{设计:'模板'},schedules:[],categories:['设计'],jobs:[],
  manual_search:null,active_manual:null,ranked:[],imports:[],snapshot:null,listings:[],heat_history:{enabled:false,watched:[],windows:{},directions}});
 api.post.mockResolvedValue({rows:[]});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'更多分析'}));
 fireEvent.click(screen.getByRole('button',{name:'近 3 天升温的资料方向'}));
 fireEvent.click(screen.getByText('拼豆图纸'));
 expect(screen.getByRole('link',{name:'拼豆图纸 PDF'}).getAttribute('href')).toContain('100001');
 expect(api.post).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'资料方向'}));
 fireEvent.click(screen.getByRole('button',{name:'7 天试卖对比'}));
 expect(await screen.findByText(/当前账号和价格下暂无试卖商品/)).toBeTruthy();
 expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'trial_report'}}));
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
 expect(await screen.findByLabelText('第 1 名')).toBeTruthy();
 expect(screen.getByText('样例网盘图纸')).toBeTruthy();
 expect(screen.getByRole('link',{name:'数据来源'}).getAttribute('href')).toBe(source.source_url);
 fireEvent.click(screen.getByRole('button',{name:'采集热度榜'}));
 fireEvent.click(screen.getByRole('button',{name:'全站网盘发货热榜'}));
 expect(screen.getByText('样例网盘图纸')).toBeTruthy();
 // 当前全站视图因策略刷新变为空榜时，同一次渲染回到已有样本。
 const sampleItem={...item,title:'已有采集样本'};
 api.get.mockResolvedValue({...data,ranking_source:{...source,items:[],missing:1,reason:'缺少排序指标'},
  sample_board:{...options,total:1,checked:1,eligible:1,missing:0,items:[sampleItem]}});
 api.post.mockResolvedValue({});
 fireEvent.click(screen.getByRole('button',{name:'保存默认策略'}));
 expect(await screen.findByRole('heading',{name:'采集热度榜'})).toBeTruthy();
 expect(screen.getByText('已有采集样本')).toBeTruthy();
 expect(screen.queryByRole('button',{name:'全站网盘发货热榜'})).toBeNull();
 expect(screen.queryByText('样例网盘图纸')).toBeNull();
});

// 验证没有全站快照时按真实样本展示，手动采集携带当前策略。
it('样本榜使用实际覆盖件数，并可在没有完整来源时采集',async()=>{
 cleanup();
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const item={item_id:'100001',title:'已核验的网盘图纸',price:'2',url:'/',images:[],seller:'测试卖家',seller_url:'/',want_count:20};
 const sample={...options,total:23,checked:6,eligible:2,missing:1,captured:1700000000,items:[item]};
 api.get.mockResolvedValue({options,sample_board:sample,ranking_source:{available:false,reason:'未接入'},schedules:[],jobs:[],ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 expect(await screen.findByText('已核验的网盘图纸')).toBeTruthy();
 expect(screen.getByText(/累计看到 23 件/).textContent).toContain('已有详情 6 件');
 expect(screen.getByText(/累计看到 23 件/).textContent).toContain('缺少想要数据 1 件');
 fireEvent.click(screen.getByRole('button',{name:'立即采集'}));
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'sample',options}})));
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
 expect((screen.getByRole('button',{name:'上一页'}) as HTMLButtonElement).disabled).toBe(true);
 for(let page=2;page<=5;page++){
  fireEvent.click(screen.getByRole('button',{name:'下一页'}));
  await screen.findByText('第 '+page+' / 5 页');
  await waitFor(()=>expect((screen.getByRole('button',{name:'上一页'}) as HTMLButtonElement).disabled).toBe(false));
 }
 expect(screen.getAllByLabelText(/第 \d+ 名/)).toHaveLength(8);
 expect(screen.getByLabelText('第 48 名')).toBeTruthy();
 expect(screen.queryByLabelText('第 1 名')).toBeNull();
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

it('第十一件可保存候选，替换重点并查看真实采集批次',async()=>{
 cleanup();api.post.mockReset();
 const watched=Array.from({length:10},(_,i)=>String(110000+i));
 const row=(id:string)=>({item:id,title:'重点 '+id,counts:{want_count:12},available:true,samples:1,at:1700000000,change:{},rising_sellers:0});
 const options={minimum:'0.5',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const item={item_id:'120000',title:'图纸样本',images:[],price:'1',seller:'卖家',url:'/',seller_url:'/',file_evidence:'网盘发货'};
 const board={options,schedules:[],jobs:[],history_total:1,ranked:[],imports:[],listings:[],
  sample_board:{...options,total:1,checked:1,eligible:1,missing:0,items:[item]},
  heat_history:{enabled:true,watched,candidates:[],windows:{'1':watched.map(row)},rising_windows:{'1':[]}}};
 api.get.mockResolvedValue(board);
 api.post.mockImplementation(async(_path,{body})=>{
  if(body.action==='heat_watch')api.get.mockResolvedValue({...board,heat_history:{...board.heat_history,candidates:[{item:item.item_id,title:item.title}]}});
  if(body.action==='sample_history')return {runs:[{id:1,scheduled:true,state:'done',created:1700000000,message:'本轮已完成',
   cards:[{...item,new:true}],details:[{...item,want_count:11}]}],page:1,pages:1,total:1};
  return {};
 });
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'保存候选'}));
 await screen.findByRole('button',{name:'移出观察'});
 fireEvent.click(screen.getByRole('button',{name:'近期升温'}));
 expect(screen.getByText(/暂无想要净增为正/)).toBeTruthy();
 fireEvent.click(screen.getByText('候选名单（1）'));
 fireEvent.click(screen.getByRole('button',{name:'设为重点'}));
 fireEvent.change(screen.getByRole('combobox',{name:'选择换出的重点商品'}),{target:{value:watched[0]}});
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'heat_prioritize',item:item.item_id,replace:watched[0]}})));
 fireEvent.click(screen.getByRole('button',{name:'历史采集 1 批'}));
 const run=await screen.findByText(/首次发现 1 件/);fireEvent.click(run);
 expect(screen.getByText(/想要 11/)).toBeTruthy();
});
