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

// 用可控的提交响应验证服务器应答之前及之后的按钮反馈。
it('点击时立即显示提交状态并在按钮旁呈现已完成请求的失败原因',async()=>{
 const board={options:{category:'设计素材',topics:['设计素材'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'},
  snapshot:null,topic_queries:{'设计素材':'原创素材包'},schedules:[],categories:['设计素材'],jobs:[],manual_search:null,active_manual:null,ranked:[],imports:[],listings:[]};
 api.get.mockResolvedValueOnce(board).mockResolvedValue({...board,manual_search:{id:9,kind:'search',state:'failed',message:'闲鱼限制了云端访问',created:0}});
 let finish=()=>{};
 api.post.mockImplementation(()=>new Promise<void>(resolve=>{finish=resolve}));
 render(<Selection/>);
 const start=await screen.findByRole('button',{name:'立即选品'});
 await waitFor(()=>expect(start.hasAttribute('disabled')).toBe(false));
 fireEvent.click(start);
 expect(await screen.findByRole('button',{name:'正在提交…'})).toBeTruthy();
 finish();
 expect(await screen.findByText('选品失败 · 闲鱼限制了云端访问')).toBeTruthy();
 expect(screen.getByRole('button',{name:'立即选品'}).hasAttribute('disabled')).toBe(false);
});

// 验证访问中断后保留历史榜，页面把采集时间和本次状态分开显示。
it('访问中断时显示历史榜单数量',async()=>{
 cleanup();
 const options={category:'学习资料',topics:['学习资料'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,topic_queries:{'学习资料':'PDF'},schedules:[],categories:options.topics,jobs:[],
  manual_search:{id:14,kind:'search',state:'blocked',message:'闲鱼限制了云端访问，本次未生成新榜。',created:200},
  snapshot:{source:'cloud',account:'123',sort:'want_count',captured:100,query:'PDF'},active_manual:null,
  ranked:[{item_id:'1234567',title:'PDF 资料',price:'1',url:'/',seller_url:'/',seller:'卖家',images:[]}],imports:[],listings:[]});
 render(<Selection/>);
 expect(await screen.findByText(/读取已中断.*当前展示上次保存的 1 件商品/)).toBeTruthy();
 expect(screen.getByText('PDF 资料')).toBeTruthy();
});

// 验证默认先显示榜单，两个辅助入口可以独立打开，分享表单支持回车提交。
it('在策略中展开定时任务，在分享导入中解析链接',async()=>{
 cleanup();
 const options={category:'设计素材',topics:['设计素材'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,
  active_manual:null,snapshot:null,ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 const schedule=await screen.findByRole('button',{name:'定时任务'});
 expect(schedule.getAttribute('aria-expanded')).toBe('false');
 expect(screen.queryByRole('button',{name:'添加定时任务'})).toBeNull();
 expect(screen.queryByRole('button',{name:'解析商品'})).toBeNull();
 fireEvent.click(schedule);
 fireEvent.click(screen.getByRole('button',{name:'添加定时任务'}));
 expect(screen.getByRole('group',{name:'定时任务设置'})).toBeTruthy();
 fireEvent.click(schedule);
 fireEvent.click(screen.getByRole('button',{name:'分享导入 0'}));
 const input=screen.getByLabelText('闲鱼商品链接或分享文本');
 const text='https://www.goofish.com/item?id=1234567';
 fireEvent.change(input,{target:{value:text}});
 fireEvent.submit(input.closest('form')!);
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'import',text}})));
 fireEvent.click(screen.getByRole('button',{name:'虚拟商品热度榜 0'}));
 expect(screen.queryByRole('button',{name:'解析商品'})).toBeNull();
 fireEvent.click(schedule);
 expect(screen.getByRole('group',{name:'定时任务设置'})).toBeTruthy();
});

// 验证按北京时间跨日期、月日与时分秒补零，并且按商品榜单的来源展示搜索词。
it('加粗显示精确到秒的北京时间，并单列搜索词',async()=>{
 cleanup();
 const options={category:'学习资料',topics:['学习资料'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const query='PPT 课件、电子手账模板';
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,
  active_manual:null,snapshot:{source:'archive',partial:true,sort:'want_count',captured:Date.parse('2026-03-06T16:01:03Z')/1000,query},
  ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 const time=await screen.findByText('2026-03-07 00：01:03 秒');
 expect(time.tagName).toBe('TIME');
 expect(time.classList.contains('font-bold')).toBe(true);
 expect(screen.getByText('选品时间').nextElementSibling).toBe(time);
 expect(time.getAttribute('datetime')).toBe('2026-03-06T16:01:03.000Z');
 expect(screen.getByText('搜索词').nextElementSibling?.textContent).toBe(query);
 expect(screen.getByText('历史采集 · goofish-cli')).toBeTruthy();
 expect(screen.getByText('部分榜单')).toBeTruthy();
});

// 历史快照兼容原来的搜索词展示，自动发现的快照能展开查看来源和多卖家热度。
it('空关键词展示自动发现入口和实际词源',async()=>{
 cleanup();
 const options={category:'设计素材',topics:['设计素材'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,active_manual:null,
  snapshot:{source:'cloud',sort:'want_count',captured:100,query:'配色模板',query_plan:[{term:'配色模板',source:'title',sellers:2,top_wants:[83,21]}]},
  ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 expect(await screen.findByPlaceholderText('留空自动发现，填词仅搜该词')).toBeTruthy();
 fireEvent.click(screen.getByText('自动发现 · 本轮选词 1 个'));
 expect(screen.getByText('商品标题')).toBeTruthy();
 expect(screen.getByText('配色模板')).toBeTruthy();
 expect(screen.getByText(/83 \/ 21 人想要/)).toBeTruthy();
});

// 失败的来源商品可以显式重试原批次；切换到另一目标账号只显示该账号的状态。
it('区分上传失败、结果未知与已发布，重试使用原批次',async()=>{
 cleanup();
 const options={topics:['学习资料'],minimum:'0',maximum:'5',keyword:'',sort:'want_count',weekdays:[],at:'09:00'};
 const product={item_id:'1234567',title:'图解 PDF',images:[],price:'1',seller:'卖家',seller_url:'/',url:'/'};
 const listing={item:product.item_id,target:'123',batch:'batch_old',status:'failed',row_status:'failed',failure_kind:'publish',error_message:'上传图片名称过长'};
 const board={options,topic_queries:{},schedules:[],categories:options.topics,jobs:[],ranked:[product],imports:[],listings:[listing]};
 api.get.mockResolvedValue(board);
 render(<Selection/>);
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

// 模拟点击标签时浏览器先将焦点移到页面，再激活对应复选框的事件顺序。
it('探索方向可从全选取消单项、只选一个方向，并提交实际勾选的集合',async()=>{
 cleanup();
 const categories=['软件工具','AI 素材','电子书'];
 const options={category:categories[0],topics:categories,keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,categories,topic_queries:{},schedules:[],jobs:[],manual_search:null,active_manual:null,
  snapshot:null,ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 const summary=await screen.findByLabelText('探索方向 · 全部方向');
 const panel=summary.closest('details')!;
 panel.open=true;
 fireEvent.focusOut(summary,{relatedTarget:null});
 expect(panel.open).toBe(true);
 const all=screen.getByRole('checkbox',{name:'全选'}) as HTMLInputElement;
 fireEvent.click(screen.getByText('电子书',{selector:'span'}));
 expect(all.indeterminate).toBe(true);
 expect(screen.getByLabelText('探索方向 · 已选 2 个方向')).toBeTruthy();
 fireEvent.click(all);
 expect(all.checked).toBe(true);
 fireEvent.click(all);
 expect(screen.getByRole('button',{name:'立即选品'}).hasAttribute('disabled')).toBe(true);
 fireEvent.click(screen.getByLabelText('AI 素材'));
 expect(screen.getByLabelText('探索方向 · AI 素材')).toBeTruthy();
 const save=screen.getByRole('button',{name:'保存默认策略'});
 fireEvent.pointerDown(save);
 expect(panel.open).toBe(false);
 fireEvent.click(save);
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',
   expect.objectContaining({body:{action:'save_defaults',options:{...options,topics:['AI 素材']}}})));
});

it('关键词搜索保留网页原序，只在本地筛价格',async()=>{
 cleanup();
 const options={category:'电子书',topics:['电子书'],keyword:'示例模板',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const cards=[{position:1,item_id:'1234567',title:'主机出租',price:'100',want_label:'36人想要',within_price:false},
              {position:2,item_id:'1234568',title:'度盘秒发',price:'2',want_label:'3人想要',within_price:true}];
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],active_manual:null,
   manual_search:{id:45,kind:'search',state:'done',message:'读取完成',created:100,web_results:{captured:Date.parse('2026-12-08T10:00:03Z')/1000,query:'示例模板',minimum:'0',maximum:'5',cards}},
   snapshot:null,ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 expect((await screen.findByRole('button',{name:'闲鱼网页结果 2'})).getAttribute('aria-pressed')).toBe('true');
 const captured=screen.getByText('搜索时间').nextElementSibling;
 expect(captured?.textContent).toBe('2026-12-08 18：00:03 秒');
 expect(captured?.classList.contains('font-bold')).toBe(true);
 expect(screen.getAllByRole('link').map(link=>link.textContent)).toEqual(['主机出租','度盘秒发']);
 fireEvent.click(screen.getByLabelText(/只看本次价格范围/));
 expect(screen.getAllByRole('link').map(link=>link.textContent)).toEqual(['度盘秒发']);
 expect(screen.queryByRole('button',{name:'核验详情'})).toBeNull();
 expect(screen.queryByRole('button',{name:/批量核验候选/})).toBeNull();
 expect(screen.queryByRole('button',{name:/虚拟商品热度榜/})).toBeNull();
 expect(screen.queryByRole('combobox',{name:'热度排序'})).toBeNull();
 expect(screen.queryByRole('button',{name:'一键发布'})).toBeNull();
});

it('搜索失败回看旧首屏时分别显示当前任务和旧搜索的时间',async()=>{
 cleanup();
 const options={category:'电子书',topics:['电子书'],keyword:'示例模板',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const board={options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],active_manual:null,snapshot:null,ranked:[],imports:[],listings:[],
   manual_search:{id:46,kind:'search',state:'blocked',message:'搜索中断',created:Date.parse('2026-12-08T10:08:00Z')/1000},
   prior_page:{id:45,kind:'search',state:'done',message:'',created:Date.parse('2026-12-08T10:01:02Z')/1000,web_results:{query:'示例模板',minimum:'0',maximum:'5',cards:[]}}};
 api.get.mockResolvedValue(board);
 render(<Selection/>);
 expect((await screen.findByText('搜索发起时间')).nextElementSibling?.textContent).toBe('2026-12-08 18：01:02 秒');
 expect(screen.getByText('任务发起时间').nextElementSibling?.textContent).toBe('2026-12-08 18：08:00 秒');
});

it('关键词搜索时不需要选择探索方向，清空关键词后恢复方向选择',async()=>{
 cleanup();
 const options={category:'电子书',topics:['电子书'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 api.get.mockResolvedValue({options,categories:options.topics,topic_queries:{},schedules:[],jobs:[],manual_search:null,active_manual:null,snapshot:null,ranked:[],imports:[],listings:[]});
 api.post.mockResolvedValue({});
 render(<Selection/>);
 const direction=await screen.findByLabelText('探索方向 · 全部方向');
 direction.closest('details')!.open=true;
 fireEvent.click(screen.getByRole('checkbox',{name:'全选'}));
 expect(screen.getByRole('button',{name:'立即选品'}).hasAttribute('disabled')).toBe(true);
 const input=screen.getByLabelText('闲鱼搜索词');
 fireEvent.change(input,{target:{value:'示例模板'}});
 expect(screen.queryByText('探索方向')).toBeNull();
 expect(screen.getByRole('button',{name:'搜索首屏'}).hasAttribute('disabled')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'搜索首屏'}));
 await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'search',options:{...options,topics:[],keyword:'示例模板'}}})));
 fireEvent.change(input,{target:{value:''}});
 expect(screen.getByLabelText('探索方向 · 选择方向')).toBeTruthy();
});

// 验证已发布的分享也可移出导入列表，成功后计数与空列表同步刷新。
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
  const imports=await screen.findByRole('button',{name:'分享导入 1'});
  expect(screen.queryByRole('button',{name:'删除'})).toBeNull();
  fireEvent.click(imports);
  const remove=screen.getByRole('button',{name:'删除'});
  fireEvent.click(remove);expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(remove);
  await screen.findByRole('button',{name:'分享导入 0'});
  expect(screen.getByText('还没有导入商品')).toBeTruthy();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/api/v1/selection',
   expect.objectContaining({body:{action:'delete_import',item:product.item_id}}));
  fireEvent.click(screen.getByRole('button',{name:'虚拟商品热度榜 1'}));
  expect(screen.getByText('查看闲鱼商品')).toBeTruthy();
 }finally{confirm.mockRestore()}
});

// 中断时本轮搜索卡和历史已核验榜单分别呈现，搜索卡只允许打开闲鱼原商品。
it('详情不可读时保留搜索页想要人数与商品链接',async()=>{
 cleanup();
 const topics=['电子书'];
 const options={category:'电子书',topics,keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const card={item_id:'100123456789',title:'趣味数学电子书 PDF',price:'2',want_label:'1.2万人想要'};
 api.get.mockResolvedValue({options,categories:topics,topic_queries:{},schedules:[],jobs:[],manual_search:{
  id:123,kind:'search',state:'blocked',message:'闲鱼限制了云端访问',created:100,unverified:[card]},
  active_manual:null,snapshot:null,ranked:[],imports:[],listings:[]});
 render(<Selection/>);
 fireEvent.click(await screen.findByText('本轮搜索候选 · 1 件（详情待核验）'));
 expect(screen.getByRole('link',{name:card.title}).getAttribute('href')).toBe('https://www.goofish.com/item?id='+card.item_id);
 expect(screen.getByText(/1.2万人想要/)).toBeTruthy();
 expect(screen.queryByRole('button',{name:'一键发布'})).toBeNull();
});

// 覆盖用户在近期升温中选择周期、读取真实差值、管理观察和提交复查的路径。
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

// 资料方向使用本地快照；切页只读取本实例的试卖统计。
it('从升温方向展开商品和空试卖对比',async()=>{
 cleanup();api.post.mockClear();
 const options={category:'设计',topics:['设计'],keyword:'',minimum:'0',maximum:'5',sort:'want_count',weekdays:[],at:'09:00'};
 const directions={minimum:'0',maximum:'5',ranked:[{name:'拼豆图纸',samples:2,sellers:2,delta:5,
  items:[{item:'100001',title:'拼豆图纸 PDF',price:'2',delta:3,ready:false}]}],leads:[],missing:1};
 api.get.mockResolvedValue({options,topic_queries:{设计:'模板'},schedules:[],categories:['设计'],jobs:[],
  manual_search:null,active_manual:null,ranked:[],imports:[],snapshot:null,listings:[],heat_history:{enabled:false,watched:[],windows:{},directions}});
 api.post.mockResolvedValue({rows:[]});
 render(<Selection/>);
 fireEvent.click(await screen.findByRole('button',{name:'近 3 天升温的资料方向'}));
 fireEvent.click(screen.getByText('拼豆图纸'));
 expect(screen.getByRole('link',{name:'拼豆图纸 PDF'}).getAttribute('href')).toContain('100001');
 expect(api.post).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'7 天试卖对比'}));
 expect(await screen.findByText(/当前账号和价格下暂无试卖商品/)).toBeTruthy();
 expect(api.post).toHaveBeenCalledWith('/api/v1/selection',expect.objectContaining({body:{action:'trial_report'}}));
});
