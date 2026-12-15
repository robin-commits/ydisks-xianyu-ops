// @vitest-environment jsdom
import { act,cleanup,fireEvent,render,screen,waitFor } from '@testing-library/react';
import { afterEach,beforeEach,describe,expect,test,vi } from 'vitest';
import { getAccountOrder } from '../../../../shared/accounts/accountOrder';
import type { Item } from '../api';

// itemListMocks 保存商品列表页面使用的 API 和 Hook 替身。
const itemListMocks = vi.hoisted(/* itemListMockFactory 创建列表加载与 AI 配置替身。 */ () => ({
  getSellerItemContent: vi.fn(), saveSellerItemContent: vi.fn(),
  openAddModal: vi.fn(), recommendPublishCategory: vi.fn(),
  getOffShelfItems: vi.fn(),
  deleteOffShelfItem: vi.fn(),
  relistOffShelfItem: vi.fn(),
  unpublishItem: vi.fn(),
  getAccountDetails: vi.fn(),
  getItemPublishBatches: vi.fn(),
  getItems: vi.fn(),
  getShippingRules: vi.fn(),
  getItemAISettings: vi.fn(),
  updateItemAISettings: vi.fn(),
}));

vi.mock('../api', /* itemListAPIMockFactory 提供页面和真实 AI 弹窗共享的 API 替身。 */ () => ({
  recommendPublishCategory: itemListMocks.recommendPublishCategory,
  getSellerItemContent: itemListMocks.getSellerItemContent, saveSellerItemContent: itemListMocks.saveSellerItemContent,
  getOffShelfItems: itemListMocks.getOffShelfItems,
  deleteOffShelfItem: itemListMocks.deleteOffShelfItem,
  relistOffShelfItem: itemListMocks.relistOffShelfItem,
  unpublishItem: itemListMocks.unpublishItem,
  getAccountDetails: itemListMocks.getAccountDetails,
  getItemPublishBatches: itemListMocks.getItemPublishBatches,
  getItems: itemListMocks.getItems,
  getShippingRules: itemListMocks.getShippingRules,
  getItemAISettings: itemListMocks.getItemAISettings,
  updateItemAISettings: itemListMocks.updateItemAISettings,
  itemErrorMessage: /* itemErrorMessageMock 将 Error 转换为用户可见文本。 */ (/* error 是 API 替身抛出的失败原因。 */ error: unknown, fallback: string) => error instanceof Error ? error.message : fallback,
}));

vi.mock('../hooks', /* itemPublishBatchHookMockFactory 提供关闭状态的批量发布流程。 */ () => ({
  useItemPublishBatch: /* itemPublishBatchHookMock 返回页面解构所需的稳定批量状态。 */ () => ({
    showBatchModal: false, batchLoading: false, batchPhase: 'upload', batchFile: null, setBatchFile: vi.fn(), batchImagesZip: null, setBatchImagesZip: vi.fn(),
    batchCategoryKeyword: '', setBatchCategoryKeyword: vi.fn(), batchCategoryLoading: false,
    batchFallbackCategory: { catId: '', catName: '', channelCatId: '', tbCatId: '' }, setBatchFallbackCategory: vi.fn(),
    batchPreview: null, batchDetail: null, recentBatch: null, setRecentBatch: vi.fn(), batchLocations: [], batchLocation: null,
    batchPublishIntervalSeconds: 5, setBatchPublishIntervalSeconds: vi.fn(), setBatchLocations: vi.fn(), setBatchLocation: vi.fn(),
    openBatchModal: vi.fn(), handleRecommendBatchCategory: vi.fn(), openRecentBatchResult: vi.fn(), handlePreviewBatch: vi.fn(), handleStartBatch: vi.fn(),
    handleCancelBatch: vi.fn(), abandonBatchPreview: vi.fn(), closeBatchModal: vi.fn(), handleRetryBatchFailed: vi.fn(),
  }),
}));

vi.mock('../itemActions', /* itemActionsMockFactory 提供关闭状态的商品编辑与发布动作。 */ () => ({
  useItemActions: /* itemActionsHookMock 返回页面解构所需的稳定普通商品状态。 */ () => ({
    loading: false, publishing: false, showEditModal: false, setShowEditModal: vi.fn(), showAddModal: false, setShowAddModal: vi.fn(),
    showPublishModal: false, setShowPublishModal: vi.fn(), locationLoading: false, publishLocations: [], setPublishLocations: vi.fn(),
    publishLocation: null, setPublishLocation: vi.fn(), publishCategoryKeyword: '', setPublishCategoryKeyword: vi.fn(), publishCategoryLoading: false,
    publishCategory: null, setPublishCategory: vi.fn(), selectedItem: null, editForm: {}, setEditForm: vi.fn(), addForm: {}, setAddForm: vi.fn(),
    publishForm: { cookie_id: '', title: '', description: '', price: '', original_price: '', quantity: '1', postage_mode: 'free', postage: '', images: [], specs: [], skuRows: [] },
    setPublishForm: vi.fn(), publishImagePreviews: [], handleSync: vi.fn(), handleEdit: vi.fn(), handleSaveEdit: vi.fn(), handleDelete: vi.fn(),
    handleAddItem: vi.fn(), handlePublishItem: vi.fn(), handleRecommendPublishCategory: vi.fn(), downloadPublishTemplate: vi.fn(), openAddModal: itemListMocks.openAddModal,
    openPublishModal: vi.fn(), locateForPublish: vi.fn(),
  }),
}));

vi.mock('../components/BatchPhaseIndicator', /* batchIndicatorMockFactory 隐藏本用例无关的批量阶段组件。 */ () => ({ BatchPhaseIndicator: /* BatchPhaseIndicatorMock 不渲染批量阶段。 */ () => null }));
vi.mock('../components/ManualLocationPicker', /* locationPickerMockFactory 隐藏本用例无关的地点弹窗。 */ () => ({ ManualLocationPicker: /* ManualLocationPickerMock 不渲染地点弹窗。 */ () => null }));

vi.mock('../../../../shared/accounts/accountOrder', /* 使用真实排序函数及可控的偏好读取。 */ async importOriginal => ({
  ...await importOriginal<typeof import('../../../../shared/accounts/accountOrder')>(),
  getAccountOrder: vi.fn().mockResolvedValue([]),
}));

import ItemList from './ItemList';
import { ItemAISettingsModal } from '../components/ItemAISettingsModal';

// itemFixture 是列表 DTO 直接提供 AI 摘要状态的商品样本。
const itemFixture: Item = { id: 'item-1', cookie_id: 'account-1', item_id: 'item-1', item_title: '测试商品', item_price: '99', ai_override: 'enabled' };

describe('ItemList 商品级 AI 入口', /* itemListAISuite 验证列表摘要、按需读取和保存后局部更新。 */ () => {
  beforeEach(/* itemListMockReset 恢复商品列表和 AI 配置默认响应。 */ () => {
    vi.clearAllMocks();
    itemListMocks.getAccountDetails.mockResolvedValue([{ id: 'account-1', enabled: true, auto_confirm: false, remark: '测试账号' }]);
    itemListMocks.getItems.mockResolvedValue([itemFixture]);
    itemListMocks.getShippingRules.mockResolvedValue([]);
    itemListMocks.getItemPublishBatches.mockResolvedValue([]);
    itemListMocks.getItemAISettings.mockResolvedValue({ ai_override: 'enabled', item_context: '材质：全新' });
    itemListMocks.updateItemAISettings.mockResolvedValue({ ai_override: 'disabled', item_context: '材质：全新' });
  });

  afterEach(/* itemListCleanup 清理页面 DOM。 */ () => cleanup());

  test('优先恢复会话中的商品账号，并将手动切换回传应用壳', /* 验证恢复账号不会被排序首位覆盖。 */ async () => {
    itemListMocks.getAccountDetails.mockResolvedValue([{ id: 'account-1' }, { id: 'account-2' }]);
    // onAccountChange 收集商品页确认后的账号，供规则页继承。
    const onAccountChange = vi.fn();
    render(<ItemList initialAccountId="account-2" onAccountChange={onAccountChange} onConfigureDelivery={vi.fn()} />);
    await waitFor(/* 等待账号摘要加载后同步默认选择。 */ () => expect(onAccountChange).toHaveBeenLastCalledWith('account-2'));
    // account 是商品页当前账号选择器。
    const account = screen.getByRole<HTMLSelectElement>('combobox', { name: '当前账号' });
    expect(account.value).toBe('account-2');
    fireEvent.change(account, { target: { value: 'account-1' } });
    await waitFor(/* 等待手动选择回传至应用壳。 */ () => expect(onAccountChange).toHaveBeenLastCalledWith('account-1'));
  });

  test('会话中的账号已删除时回退到排序首位', /* 验证继承账号失效后的可用默认值。 */ async () => {
    // onAccountChange 只允许回传当前账号列表中存在的账号。
    const onAccountChange = vi.fn();
    render(<ItemList initialAccountId="removed-account" onAccountChange={onAccountChange} onConfigureDelivery={vi.fn()} />);
    await waitFor(/* 等待首屏账号校验完成。 */ () => expect(onAccountChange).toHaveBeenLastCalledWith('account-1'));
    expect(onAccountChange).not.toHaveBeenCalledWith('removed-account');
  });

  test('列表不逐商品读取，点击 Bot 入口后才加载并更新卡片状态', /* lazyItemAISettingsCase 验证按需请求边界。 */ async () => {
    render(<ItemList onConfigureDelivery={vi.fn()} itemAISettingsModal={ItemAISettingsModal} />);
    await waitFor(/* listLoadedAssertion 等待列表 DTO 状态展示。 */ () => expect(screen.getByText('已启用')).toBeTruthy());
    expect(itemListMocks.getItemAISettings).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '配置商品 AI 客服：测试商品' }));
    await waitFor(/* detailRequestAssertion 等待用户点击后发起单商品配置读取。 */ () => expect(itemListMocks.getItemAISettings).toHaveBeenCalledWith('account-1', 'item-1', expect.objectContaining({ signal: expect.any(AbortSignal) })));
    await waitFor(/* contextLoadedAssertion 等待商品专属资料写入弹窗。 */ () => expect(screen.getByDisplayValue('材质：全新')).toBeTruthy());
    fireEvent.click(screen.getByRole('radio', { name: /强制停用/ }));
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }));
    await waitFor(/* cardStateAssertion 等待保存后的列表摘要局部更新。 */ () => expect(screen.getByText('已停用')).toBeTruthy());
    expect(itemListMocks.getItems).toHaveBeenCalledTimes(1);
  });

  test('按已保存顺序选择首个账号，切换后只显示该账号的商品', /* 验证商品列表与同步共用一个选择器。 */ async () => {
    vi.mocked(getAccountOrder).mockResolvedValueOnce(['account-2', 'account-1']);
    itemListMocks.getAccountDetails.mockResolvedValue([
      { id: 'account-1', enabled: true, auto_confirm: false, remark: '账号一' },
      { id: 'account-2', enabled: true, auto_confirm: false, remark: '账号二' },
    ]);
    itemListMocks.getItems.mockResolvedValue([
      itemFixture,
      { ...itemFixture, id: 'item-2', item_id: 'item-2', cookie_id: 'account-2', item_title: '第二个账号商品' },
    ]);
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('第二个账号商品');
    expect(screen.queryByText('测试商品')).toBeNull();
    // account 是商品同步和列表共用的账号选择器。
    const account = screen.getByRole<HTMLSelectElement>('combobox', { name: '当前账号' });
    expect(account.value).toBe('account-2');
    expect(Array.from(account.options, option => option.text)).toEqual(['账号二', '账号一']);
    expect(itemListMocks.getItems).toHaveBeenCalledExactlyOnceWith('account-2', {signal: expect.any(AbortSignal)});
    expect(screen.queryByLabelText('按账号筛选商品列表')).toBeNull();
    fireEvent.change(account, { target: { value: 'account-1' } });
    await screen.findByText('测试商品');
    expect(screen.queryByText('第二个账号商品')).toBeNull();
    expect(itemListMocks.getItems).toHaveBeenLastCalledWith('account-1', {signal: expect.any(AbortSignal)});
  });

  test('账号选择器隐藏昵称末尾的平台数字编号', /* 确认账号编号不进入用户可见名称。 */ async () => {
    itemListMocks.getAccountDetails.mockResolvedValue([
      { id: 'account-1', enabled: true, auto_confirm: false, nickname: '方 · 220861' },
    ]);
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    const account = await screen.findByRole<HTMLSelectElement>('combobox', { name: '当前账号' });
    await waitFor(() => expect(Array.from(account.options, option => option.text)).toEqual(['方']));
    expect(account.textContent).not.toContain('220861');
  });

  test('切换账号时取消旧列表，旧账号延迟返回不能覆盖当前结果', async () => {
    let complete!: (rows: Item[]) => void;
    itemListMocks.getAccountDetails.mockResolvedValue([{id:'account-1'}, {id:'account-2'}]);
    itemListMocks.getItems.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }))
      .mockResolvedValueOnce([{...itemFixture,cookie_id:'account-2', item_title:'切换后的商品'}]);
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await waitFor(() => expect(itemListMocks.getItems).toHaveBeenCalledTimes(1));
    const previous = itemListMocks.getItems.mock.calls[0][1].signal as AbortSignal;
    fireEvent.change(screen.getByRole('combobox', {name:'当前账号'}),{target:{value:'account-2'}});
    await screen.findByText('切换后的商品');
    expect(previous.aborted).toBe(true);
    await act(async () => { complete([itemFixture]); });
    expect(screen.getByText('切换后的商品')).toBeTruthy();
    expect(screen.queryByText('测试商品')).toBeNull();
  });

  test('更多菜单失焦后仍可登记，点外部或按 Escape 收起', async () => {
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('测试商品');
    const more = screen.getByRole('button', {name:'更多'});
    const register = () => screen.queryByRole('button', {name:'按闲鱼 ID 手工登记'});
    fireEvent.click(more);
    expect(screen.queryByText('最近批次结果')).toBeNull();
    fireEvent.blur(more, {relatedTarget: null});
    fireEvent.click(register()!);
    expect(itemListMocks.openAddModal).toHaveBeenCalledTimes(1);
    expect(register()).toBeNull();
    fireEvent.click(more);
    fireEvent.pointerDown(document.body);
    expect(register()).toBeNull();
    fireEvent.click(more);
    fireEvent.keyDown(register()!, {key:'Escape'});
    expect(document.activeElement).toBe(more);
    expect(register()).toBeNull();
  });

  test('从卡片编辑闲鱼真实描述并向同一商品保存', async () => {
    const fields = {title: '线上标题', description: '线上原描述', price: '10.00'};
    itemListMocks.getSellerItemContent.mockResolvedValue({...fields, category:'摄影素材', multi_spec:false});
    itemListMocks.saveSellerItemContent.mockResolvedValue({...fields, description:'新文案'});
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('测试商品');
    expect(screen.queryByTitle('移除 Ydisks 记录')).toBeNull();
    expect(screen.getByRole('button', {name:'同步商品'})).toBeTruthy();
    expect(screen.getByRole('button', {name:'发布商品'})).toBeTruthy();
    fireEvent.click(screen.getByTitle('编辑'));
    const desc = await screen.findByDisplayValue('线上原描述');
    fireEvent.change(desc, {target:{value:'新文案'}});
    fireEvent.click(screen.getByRole('button',{name:'保存到闲鱼'}));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.queryByText(/闲鱼已保存/)).toBeNull();
    expect(itemListMocks.saveSellerItemContent).toHaveBeenCalledExactlyOnceWith('account-1', 'item-1', fields, {...fields, description:'新文案'}, undefined);
  });

  test('展开下拉框直接选择闲鱼类目，保留同基础类目的不同频道选项', async () => {
    const fields = { title:'线上标题', description:'线上原描述', price:'0.99' };
    const candidate = { cat_id:'10', cat_name:'新类目', channel_cat_id:'40' };
    const detail = {...fields, category:'原类目',category_id:'10',channel_cat_id:'20',category_revision:'sample-revision',multi_spec:false};
    let resolveCategories!: (data: unknown) => void;
    itemListMocks.getSellerItemContent.mockResolvedValueOnce(detail)
      .mockImplementationOnce(() => new Promise(resolve => { resolveCategories = resolve; }));
    itemListMocks.saveSellerItemContent.mockResolvedValue({...fields, category:'新类目',category_id:'10',channel_cat_id:'40'});
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('测试商品');
    fireEvent.click(screen.getByTitle('编辑'));
    await screen.findByDisplayValue(fields.description);
    expect(itemListMocks.getSellerItemContent).toHaveBeenCalledExactlyOnceWith('account-1','item-1', expect.any(AbortSignal), false);
    const toggle = screen.getByRole('button', {name:'商品类目'});
    fireEvent.click(toggle);
    expect(screen.getByText('正在读取推荐类目…')).toBeTruthy();
    expect(itemListMocks.getSellerItemContent).toHaveBeenLastCalledWith('account-1','item-1',expect.any(AbortSignal),true,'sample-revision');
    fireEvent.change(screen.getByLabelText('商品描述'), {target:{value:'编辑中的描述'}});
    expect(screen.getByRole<HTMLButtonElement>('button', {name:'保存到闲鱼'}).disabled).toBe(false);
    resolveCategories({...detail, category_options:[{cat_id:'10',cat_name:'原类目',channel_cat_id:'20'}, candidate]});
    fireEvent.click(await screen.findByRole('button', {name:'新类目'}));
    expect(screen.getByDisplayValue('编辑中的描述')).toBeTruthy();
    fireEvent.click(toggle);
    expect(itemListMocks.getSellerItemContent).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', {name:'新类目'}));
    fireEvent.click(screen.getByRole('button', {name:'保存到闲鱼'}));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(itemListMocks.saveSellerItemContent).toHaveBeenCalledExactlyOnceWith('account-1','item-1',fields,{...fields,description:'编辑中的描述'},{expected_id:'10',expected_channel_id:'20',target:candidate});
  });

  test('打开立即预览卡片但等待真实描述才能保存，关闭时取消尚未完成的类目读取', async () => {
    let resolveDetail!: (data: unknown) => void;
    itemListMocks.getSellerItemContent.mockImplementationOnce(() => new Promise(resolve => { resolveDetail = resolve; }))
      .mockImplementationOnce(() => new Promise(() => {}));
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('测试商品');
    fireEvent.click(screen.getByTitle('编辑'));
    expect(screen.getByDisplayValue('测试商品').matches(':disabled')).toBe(false);
    expect(screen.getByLabelText('商品描述').matches(':disabled')).toBe(true);
    fireEvent.click(screen.getByLabelText('商品类目'));
    expect(screen.getByText('正在读取商品类目…')).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>('button', {name:'保存到闲鱼'}).disabled).toBe(true);
    resolveDetail({title:'真实标题', description:'实际描述', price:'1', category:'软件', category_id:'10'});
    await screen.findByDisplayValue('实际描述');
    await screen.findByText('正在读取推荐类目…');
    const signal = itemListMocks.getSellerItemContent.mock.lastCall![2] as AbortSignal;
    fireEvent.click(screen.getByRole('button', {name:'关闭编辑'}));
    expect(signal.aborted).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  test('后台核对时能输入，保留草稿并使用闲鱼回读的其余字段', async () => {
    itemListMocks.getItems.mockResolvedValue([{...itemFixture, item_price:'¥99', item_description:'原正文'}]);
    let finish!: (data: unknown) => void;
    itemListMocks.getSellerItemContent.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const fields = {title:'真实标题', description:'原正文', price:'99.00'};
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('测试商品');
    fireEvent.click(screen.getByTitle('编辑'));
    fireEvent.change(screen.getByLabelText('商品描述'), {target:{value:'新文案'}});
    fireEvent.change(screen.getByLabelText('价格（元）'), {target:{value:'88.00'}});
    const save = screen.getByRole<HTMLButtonElement>('button',{name:'保存到闲鱼'});
    expect(save.disabled).toBe(true);
    finish({...fields,category:'原类目',category_id:'10',multi_spec:false});
    await screen.findByDisplayValue('真实标题');
    expect(screen.getByDisplayValue('新文案')).toBeTruthy();
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(itemListMocks.saveSellerItemContent).toHaveBeenCalledExactlyOnceWith('account-1','item-1',fields,{...fields, description:'新文案',price:'88.00'},undefined);
  });

  test('重开直接展示已核对的描述和类目，线上变更时保留草稿并要求核对', async () => {
    const fields = {title:'测试商品',description:'原正文',price:'99.00',category:'原类目',category_id:'10',channel_cat_id:'20',multi_spec:false,category_revision:'old'};
    const opts = [{cat_id:'10',cat_name:'其他类目',channel_cat_id:'30'}];
    let finish!: (data: unknown) => void;
    itemListMocks.getSellerItemContent.mockResolvedValueOnce(fields).mockResolvedValueOnce({...fields,category_options:opts})
      .mockImplementationOnce(() => new Promise(resolve => { finish=resolve; }));
    render(<ItemList onConfigureDelivery={vi.fn()} />);
    await screen.findByText('测试商品');
    fireEvent.click(screen.getByTitle('编辑'));
    await screen.findByDisplayValue('原正文');
    fireEvent.click(screen.getByLabelText('商品类目'));
    await screen.findByRole('button',{name:'其他类目'});
    fireEvent.click(screen.getByRole('button',{name:'关闭编辑'}));
    fireEvent.click(screen.getByTitle('编辑'));
    expect(screen.getByDisplayValue('原正文').matches(':disabled')).toBe(false);
    fireEvent.click(screen.getByLabelText('商品类目'));
    expect(screen.getByRole('button',{name:'其他类目'})).toBeTruthy();
    expect(itemListMocks.getSellerItemContent).toHaveBeenCalledTimes(2);
    fireEvent.change(screen.getByLabelText('商品描述'), {target:{value:'我的新文案'}});
    fireEvent.click(screen.getByRole('button',{name:'其他类目'}));
    expect(itemListMocks.getSellerItemContent).toHaveBeenCalledTimes(3);
    finish({...fields,description:'闲鱼新正文',category_revision:'changed'});
    await screen.findByText('闲鱼新正文');
    expect(screen.getByDisplayValue('我的新文案')).toBeTruthy();
    const save=screen.getByRole<HTMLButtonElement>('button',{name:'保存到闲鱼'});
    expect(save.disabled).toBe(true);
    fireEvent.click(screen.getByRole('button',{name:'保留我的修改'}));
    expect(save.disabled).toBe(true);
    fireEvent.click(screen.getByRole('button',{name:'使用当前类目'}));
    expect(save.disabled).toBe(false);
  });

  test('从当前账号的下架列表选择商品并确认删除', /* 验证实际请求中的账号和商品 ID。 */ async () => {
    itemListMocks.getOffShelfItems.mockResolvedValue({ items: [
      { id: 'old-1', title: '商品一' }, { id: 'old-2', title: '商品二' },
    ], has_more: false });
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    try {
      render(<ItemList onConfigureDelivery={vi.fn()} />);
      await screen.findByText('测试商品');
      fireEvent.click(screen.getByRole('button', { name: '已下架' }));
      const second = await screen.findByRole('radio', { name: /商品二/ });
      expect(screen.queryByRole('button', { name: '永久删除所选商品' })).toBeNull();
      fireEvent.click(second);
      const remove = screen.getByRole('button', { name: '永久删除所选商品' });
      fireEvent.click(remove);
      expect(itemListMocks.deleteOffShelfItem).not.toHaveBeenCalled();
      fireEvent.click(remove);
      await screen.findByText('已删除「商品二」');
      expect(itemListMocks.deleteOffShelfItem).toHaveBeenCalledExactlyOnceWith('account-1', 'old-2');
    } finally {
      confirm.mockRestore();
    }
  });

  test('下架自动移出目录，重新上架后同一商品回到列表', /* 通过两个页面入口核对刷新时点和账号归属。 */ async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    try {
      render(<ItemList onConfigureDelivery={vi.fn()} />);
      await screen.findByText('测试商品');
      itemListMocks.getItems.mockResolvedValue([]);
      fireEvent.click(screen.getByRole('button', { name: /闲鱼下架/ }));
      await waitFor(() => expect(itemListMocks.unpublishItem).toHaveBeenCalledWith('account-1', 'item-1'));
      await waitFor(() => expect(screen.queryByText('测试商品')).toBeNull());
      const other = { id: 'item-2', title: '其他商品' };
      const stale = { items: [{ id: 'item-1', title: '测试商品' }, other], has_more: false };
      itemListMocks.getOffShelfItems.mockResolvedValueOnce(stale).mockResolvedValueOnce(stale).mockResolvedValue({items:[other],has_more:false});
      fireEvent.click(screen.getByRole('button', {name:'已下架'}));
      fireEvent.click(await screen.findByRole('radio',{name:/测试商品/}));
      itemListMocks.getItems.mockResolvedValue([itemFixture]);
      fireEvent.click(screen.getByRole('button',{name:'重新上架'}));
      await screen.findByText('已重新上架「测试商品」');
      await waitFor(() => expect(itemListMocks.getOffShelfItems).toHaveBeenCalledTimes(2));
      expect(screen.queryByRole('radio', {name:/测试商品/})).toBeNull();
      expect(screen.getByRole('radio', {name:/其他商品/})).toBeTruthy();
      expect(screen.queryByRole('alert')).toBeNull();
      await waitFor(() => expect(itemListMocks.getOffShelfItems).toHaveBeenCalledTimes(3), {timeout: 4500});
      expect(itemListMocks.relistOffShelfItem).toHaveBeenCalledExactlyOnceWith('account-1','item-1');
      fireEvent.click(screen.getByRole('button',{name:'商品列表'}));
      await screen.findByText('测试商品');
    } finally { confirm.mockRestore(); }
  });

});
