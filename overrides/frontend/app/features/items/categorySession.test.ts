import { afterEach, expect, test, vi } from 'vitest';
import { recommendPublishCategory } from './api';

afterEach(() => vi.unstubAllGlobals());

const expired = () => Response.json({ code: 'upstream', message: 'FAIL_SYS_SESSION_EXPIRED::Session过期' }, { status: 502 });
const refreshed = () => Response.json({ success: true, id: 'chosen' });

test('旧版类目查询过期只刷新选中账号并重试一次相同关键词', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(expired()).mockResolvedValueOnce(refreshed())
    .mockResolvedValueOnce(Response.json({ matched: true }));
  vi.stubGlobal('fetch', fetch);
  await expect(recommendPublishCategory('chosen', '软件')).resolves.toEqual({ matched: true });
  const requests = fetch.mock.calls.map(([request]) => request as Request);
  expect(requests.map(req => new URL(req.url).pathname)).toEqual([
    '/api/v1/items/publish-categories/recommend', '/api/v1/accounts/chosen/refresh-profile', '/api/v1/items/publish-categories/recommend',
  ]);
  for (const req of [requests[0], requests[2]]) expect(await req.json()).toEqual({ cookie_id: 'chosen', keyword: '软件' });
});

test('重复过期提示重新扫码且停止', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(expired()).mockResolvedValueOnce(refreshed()).mockResolvedValueOnce(expired());
  vi.stubGlobal('fetch', fetch);
  await expect(recommendPublishCategory('chosen', '软件')).rejects.toThrow('重新扫码');
  expect(fetch).toHaveBeenCalledTimes(3);
});

test.each([{ success: true, id: 'another' }, { success: false, id: 'chosen', profile_error: 'FAIL_SYS_SESSION_EXPIRED' }])(
  '资料未确认或账号不一致时停止', async profile => {
    const fetch = vi.fn().mockResolvedValueOnce(expired()).mockResolvedValueOnce(Response.json(profile));
    vi.stubGlobal('fetch', fetch);
    await expect(recommendPublishCategory('chosen', '软件')).rejects.toThrow('重新扫码');
    expect(fetch).toHaveBeenCalledTimes(2);
  });

test.each([[502, '验证'], [409, 'FAIL_SYS_SESSION_EXPIRED'], [502, 'FAIL_SYS_TOKEN_EXPIRED']] as const)(
  '其他错误和已处理的过期提示不触发额外操作', async (status, message) => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({ code: 'upstream', message }, { status }));
    vi.stubGlobal('fetch', fetch);
    await expect(recommendPublishCategory('chosen', '软件')).rejects.toThrow(message);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
