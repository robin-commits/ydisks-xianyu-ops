import { useEffect, useState } from 'react';
import { getAccountDetails } from './api';
import { getAccountOrder, sortAccounts } from './accountOrder';

export function AnalyticsAccountSelect({ value, onChange }: { value: string; onChange: (account: string) => void }) {
  const [accounts, setAccounts] = useState<{id: string; label: string}[]>([]);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const options = {signal: controller.signal};
    setFailed(false);
    Promise.all([getAccountDetails(options), getAccountOrder(options).catch(() => [])])
      .then(([list, order]) => {
        if (!controller.signal.aborted) setAccounts(sortAccounts(list, order).map(a => ({ id: a.id, label: a.remark || a.nickname || a.id })));
      }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [attempt]);
  return <div className="flex flex-wrap items-center gap-2">
    <label className="flex items-center gap-2 text-sm font-medium text-gray-600">闲鱼账号
      <select aria-label="闲鱼账号" value={value} onChange={e => onChange(e.target.value)} className="max-w-56 rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900">
        <option value="">全部账号</option>
        {accounts.map(a => <option key={a.id} value={a.id}>{a.label}</option>)}
      </select>
    </label>
    {failed && <button className="text-sm underline" onClick={() => setAttempt(n => n+1)}>重新加载账号</button>}
  </div>;
}
