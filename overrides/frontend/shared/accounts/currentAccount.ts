import { contractClient, runContractRequest } from '../api-contract/client';
import type { RequestControlOptions } from '../http/client';

// currentAccountParams 是商品、规则和选品共同使用的当前账号设置键。
const currentAccountParams = { path: { key: 'current_account' } };

// getCurrentAccount 读取当前用户保存的选择，空值由页面按自定义排序回退。
export async function getCurrentAccount(/* options 随页面卸载取消读取。 */ options?: RequestControlOptions): Promise<string> {
  // setting 只包含非敏感账号标识。
  const setting = await runContractRequest(
    /* signal 继承页面的请求取消控制。 */ signal => contractClient.GET('/api/v1/settings/user/{key}', { params: currentAccountParams, signal }), options,
  );
  return setting.value || '';
}

// saveCurrentAccount 保存当前用户的选择，供刷新页面与定时任务复用。
export async function saveCurrentAccount(/* account 是页面校验存在后的账号标识。 */ account: string): Promise<void> {
  await runContractRequest(
    /* signal 使用共享客户端的请求期限。 */ signal => contractClient.PUT('/api/v1/settings/user/{key}', { params: currentAccountParams, body: { value: account }, signal }),
  );
}
