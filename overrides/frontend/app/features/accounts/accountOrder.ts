import { contractClient, runContractRequest } from '../../../shared/api-contract/client';
import type { RequestControlOptions } from '../../../shared/http/client';

// accountOrderPath 是保存当前 Ydisks 用户账号顺序的设置路径。
const accountOrderPath = '/api/v1/settings/user/{key}';
// accountOrderParams 是两个页面共用的用户设置键。
const accountOrderParams = { path: { key: 'account_display_order' } };

// getAccountOrder 读取保存在服务端的账号顺序。
export async function getAccountOrder(options?: RequestControlOptions): Promise<string[]> {
  // setting 是当前用户的已保存账号顺序。
  const setting = await runContractRequest(
    /* signal 随页面生命周期控制读取请求。 */ signal => contractClient.GET(accountOrderPath, { params: accountOrderParams, signal }),
    options,
  );
  try {
    // value 是持久化 JSON 解码后的顺序。
    const value: unknown = JSON.parse(setting.value || '[]');
    return Array.isArray(value) ? value.filter(/* 只读取合法账号 ID。 */ (id): id is string => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

// saveAccountOrder 保存完整的账号顺序。
export async function saveAccountOrder(order: string[]) {
  await runContractRequest(
    /* signal 控制服务端设置写入。 */ signal => contractClient.PUT(accountOrderPath, { params: accountOrderParams, body: { value: JSON.stringify(order) }, signal }),
  );
}

// sortAccounts 按已保存顺序排列账号，新加入的账号依次追加。
export function sortAccounts<T extends { id: string }>(accounts: T[], order: string[]): T[] {
  // positions 是每个已保存账号首次出现时的位置。
  const positions = new Map<string, number>();
  order.forEach(/* id 和 index 是保存的账号及其顺序。 */ (id, index) => {
    if (!positions.has(id)) positions.set(id, index);
  });
  return [...accounts].sort(/* left、right 是正在比较的账号。 */ (left, right) =>
    (positions.get(left.id) ?? order.length) - (positions.get(right.id) ?? order.length),
  );
}
