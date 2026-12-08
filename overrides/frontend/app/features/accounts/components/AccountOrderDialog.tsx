import { ArrowDown, ArrowUp } from 'lucide-react';
import { useState } from 'react';
import { createPortal } from 'react-dom';
import type { AccountDetail } from '../api';
import { saveAccountOrder } from '../accountOrder';

// AccountOrderDialogProps 包含已按当前偏好排列的账号及弹窗操作。
interface AccountOrderDialogProps {
  accounts: AccountDetail[];
  onSaved: (order: string[]) => void;
  onClose: () => void;
}

// AccountOrderDialog 通过上移和下移设置账号顺序。
export function AccountOrderDialog({ accounts, onSaved, onClose }: AccountOrderDialogProps) {
  // draft 保存尚未提交的顺序。
  const [draft, setDraft] = useState(accounts);
  // saving 与 error 表示保存状态。
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  // move 将当前账号上移或下移一位。
  function move(index: number, offset: number) {
    // next、destination 是调整后的顺序和目标位置。
    const next = [...draft];
    const destination = index + offset;
    [next[index], next[destination]] = [next[destination], next[index]];
    setDraft(next);
  }

  // save 将账号顺序写入当前用户的设置。
  async function save() {
    setSaving(true);
    setError('');
    try {
      // order 是当前从上到下排列的账号 ID。
      const order = draft.map(/* account 是当前账号。 */ account => account.id);
      await saveAccountOrder(order);
      onSaved(order);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存账号顺序失败');
    } finally {
      setSaving(false);
    }
  }

  return createPortal(
    <div className="modal-overlay-centered">
      <div className="modal-container max-w-lg" role="dialog" aria-modal="true" aria-labelledby="account-order-heading">
        <header className="modal-header">
          <h3 id="account-order-heading" className="text-lg font-extrabold">自定义账号排序</h3>
          <p className="mt-1 text-sm text-gray-600">商品管理默认显示第一位账号。</p>
        </header>
        <div className="modal-body space-y-3">
          <ol className="divide-y divide-gray-100">
            {draft.map(/* account 和 index 是待调整的账号和当前顺序。 */ (account, index) => {
              // name 是账号展示名称。
              const name = account.remark || account.nickname || account.id;
              return (
                <li key={account.id} className="flex items-center justify-between gap-3 py-3">
                  <span className="truncate font-bold">{name}</span>
                  <div className="flex gap-2">
                    <button type="button" aria-label={`上移 ${name}`} disabled={saving || index === 0} onClick={/* 上移当前账号。 */ () => move(index, -1)} className="rounded-lg bg-gray-100 p-2 disabled:opacity-30"><ArrowUp className="h-4 w-4" /></button>
                    <button type="button" aria-label={`下移 ${name}`} disabled={saving || index === draft.length - 1} onClick={/* 下移当前账号。 */ () => move(index, 1)} className="rounded-lg bg-gray-100 p-2 disabled:opacity-30"><ArrowDown className="h-4 w-4" /></button>
                  </div>
                </li>
              );
            })}
          </ol>
          {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        </div>
        <footer className="modal-footer flex justify-end gap-2">
          <button type="button" disabled={saving} onClick={onClose} className="rounded-xl bg-gray-100 px-4 py-2 font-bold">取消</button>
          <button type="button" disabled={saving} onClick={save} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{saving ? '保存中…' : '保存排序'}</button>
        </footer>
      </div>
    </div>, document.body,
  );
}
