import { afterEach, expect, test, vi } from 'vitest';
import { getAccountDetails } from './api';

afterEach(() => vi.unstubAllGlobals());

const accounts = [{ id: 'first', remark: '工作号', nickname: '工作号' }, { id: 'second', remark: '备用', nickname: '备用' }];

test('旧版列表按账号 ID 匹配真实昵称，仅补读一次', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(accounts))
    .mockResolvedValueOnce(Response.json({ nicknames: [{ id: 'second', nickname: ' 海风 ' }, { id: 'first', nickname: '白云' }] }));
  vi.stubGlobal('fetch', fetch);
  const result = await getAccountDetails(undefined, true);
  expect(result.map(row => [row.remark, row.platform_nickname])).toEqual([['工作号', '白云'], ['备用', '海风']]);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(await fetch.mock.calls[1][0].json()).toEqual({ action: 'account_nicknames' });
});

test('新版保留空昵称，其他页面和新版列表均无需补读', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(accounts))
    .mockResolvedValueOnce(Response.json([{ ...accounts[0], platform_nickname: '' }, { ...accounts[1], platform_nickname: '海风' }]));
  vi.stubGlobal('fetch', fetch);
  await getAccountDetails();
  const result = await getAccountDetails(undefined, true);
  expect(result.map(row => row.platform_nickname)).toEqual(['', '海风']);
  expect(fetch).toHaveBeenCalledTimes(2);
});

test('旧版昵称查询失败保留账号管理和原备注', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(Response.json(accounts))
    .mockResolvedValueOnce(Response.json({}, { status: 503 })));
  const result = await getAccountDetails(undefined, true);
  expect(result[0]).toMatchObject({ remark: '工作号', platform_nickname: '' });
});

/** 原开关只负责旧的即时提交，独立服务据账号返回实际设置。 */
test('按登录账号恢复售出复查开关，旧实例继续使用原开关', async () => {
  /** 补读顺序与账号顺序相反，未安装复查服务的账号不覆盖原值。 */
  const fetch = vi.fn().mockResolvedValueOnce(Response.json([{...accounts[0],auto_relist:false},{...accounts[1],auto_relist:true}]))
    .mockResolvedValueOnce(Response.json({ nicknames: [{id:'second',nickname:'乙'},{id:'first',nickname:'甲',auto_relist:true}] }));
  vi.stubGlobal('fetch',fetch);
  /** result 为编辑弹窗使用的初始设置。 */
  const result = await getAccountDetails(undefined,true);
  expect(result.map(/* 按原排序返回开关。 */r=>r.auto_relist)).toEqual([true,true]);
});
