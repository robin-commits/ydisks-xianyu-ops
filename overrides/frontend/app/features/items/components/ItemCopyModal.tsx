import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import type { AccountDetail, Item, ItemPublishBatchResponse } from '../api';
import { getItemPublishBatch, getShippingRules, previewItemCopy, startItemPublishBatch } from '../api';
import { batchStatusText } from '../batchState';

/** ItemCopyBatch 包含预检和轮询响应共有的弹窗展示字段。 */
type ItemCopyBatch = Pick<ItemPublishBatchResponse, 'id' | 'status'> & {
  rows: Pick<ItemPublishBatchResponse['rows'][number], 'title' | 'price' | 'quantity' | 'cookie_id' | 'item_id' | 'status' | 'error_message' | 'failure_kind'>[];
};

/** ItemCopyModalProps 提供源商品、可用账号及发布后页面刷新入口。 */
interface ItemCopyModalProps {
  item: Item;
  accounts: AccountDetail[];
  accountName: (id: string) => string;
  onClose: () => void;
  onPublished: () => void;
}

/** ItemCopyModal 通过 Ydisks 管理接口完成同步预检、发布和规则回读。 */
export function ItemCopyModal({ item, accounts, accountName, onClose, onPublished }: ItemCopyModalProps) {
  // target、stock 保存目标账号和库存覆盖值。
  const [target, setTarget] = useState('');
  const [stock, setStock] = useState('1');
  // preview 保存预检关联规则和批次，batch 保存查询到的最新状态。
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof previewItemCopy>>>();
  const [batch, setBatch] = useState<ItemCopyBatch>();
  // busy、error 记录提交状态与可展示错误。
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // verifiedRule 仅在目标账号规则读回成功后设置。
  const [verifiedRule, setVerifiedRule] = useState('');
  // targets 是已启用且具有平台会话的其他账号。
  const targets = accounts.filter(/* account 是待筛选的目标账号。 */ account => (
    account.id !== item.cookie_id && account.enabled && account.cookie_configured
  ));
  // row 是批次唯一的商品明细。
  const row = batch?.rows[0];
  // poll 根据批次的运行状态控制定时查询。
  const poll = batch?.status === 'running' || batch?.status === 'canceling';

  /** prepare 读取源商品并生成或恢复同步批次。 */
  async function prepare(retrySingleStock = false) {
    setBusy(true);
    setError('');
    try {
      // result 是服务器保存的同步预检和规则摘要。
      const settings = retrySingleStock ? { retrySingleStock: true } : { quantity: stock === '' ? undefined : Number(stock) };
      const result = await previewItemCopy(item.cookie_id, item.item_id, target, settings, { timeoutMs: 45_000 });
      setPreview(result);
      setBatch(result.batch);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '同步预检失败');
    } finally {
      setBusy(false);
    }
  }

  /** publish 只启动既有批次，即使请求中断也查询原批次确认结果。 */
  async function publish() {
    if (!batch) return;
    setBusy(true);
    setError('');
    try {
      await startItemPublishBatch(batch.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '提交结果暂未确认');
    }
    try {
      setBatch(await getItemPublishBatch(batch.id));
    } catch {
      setError('暂时无法查询发布结果，请重新打开同步窗口查询原任务');
    } finally {
      setBusy(false);
    }
  }

  // batchID 在批次状态查询期间保持稳定。
  const batchID = batch?.id;
  useEffect(/* pollBatch 只在发布运行期间查询批次，关闭窗口即停止查询。 */ () => {
    if (!batchID || !poll) return;
    // controller 取消正在读取的后台请求。
    const controller = new AbortController();
    // timer 由每次查询结束后续订，避免重叠请求。
    let timer: ReturnType<typeof setTimeout>;
    /** refresh 读取当前发布进度并安排下一次查询。 */
    async function refresh(id: string) {
      try {
        // next 是本次读取的批次状态。
        const next = await getItemPublishBatch(id, { signal: controller.signal });
        if (!controller.signal.aborted) setBatch(next);
      } catch {
        // 保留页面上的最后一次进度，下一个查询周期继续读取。
      }
      if (!controller.signal.aborted) timer = setTimeout(/* 续订当前任务的状态查询。 */ () => void refresh(id), 2000);
    }
    timer = setTimeout(/* 首次查询已启动任务。 */ () => void refresh(batchID), 1000);
    return /* 清理定时器和正在进行的批次查询。 */ () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [batchID, poll]);

  // publishedItemID 仅在队列确认商品与规则均收口成功后使用。
  const publishedItemID = row?.status === 'success' ? row.item_id : '';
  // publishedCookieID 是本批次记录的目标账号。
  const publishedCookieID = row?.cookie_id;
  useEffect(/* verifyRule 根据目标商品标识回读付款规则。 */ () => {
    if (!publishedItemID || !preview) return;
    // controller 关闭弹窗时取消规则回读。
    const controller = new AbortController();
    getShippingRules({ signal: controller.signal }).then(/* rules 是当前用户的自动化规则列表。 */ rules => {
      if (controller.signal.aborted) return;
      // rule 是关联到新商品且与预检名称及启用状态一致的付款规则。
      const rule = rules.find(/* entry 是待核对的目标账号规则。 */ entry => (
        entry.cookie_id === publishedCookieID && entry.item_id === publishedItemID &&
        entry.trigger_type === 'order_paid' && entry.name === preview.rule_name && entry.enabled === preview.rule_enabled
      ));
      if (rule) setVerifiedRule(String(rule.id));
      else setError('商品已同步，暂未读到对应的付款发货规则');
      onPublished();
    }).catch(/* 请求失败时保留新商品 ID 供查询。 */ () => {
      if (!controller.signal.aborted) setError('商品已同步，规则回读失败，请重新打开同步窗口核对');
    });
    return /* 弹窗关闭时释放未完成的请求。 */ () => controller.abort();
  }, [publishedItemID, publishedCookieID, preview, onPublished]);

  return createPortal(
    <div className="modal-overlay-centered">
      <div className="modal-container max-w-lg" role="dialog" aria-modal="true" aria-labelledby="item-copy-heading">
        <header className="modal-header flex items-start justify-between gap-3">
          <div>
            <h3 id="item-copy-heading" className="text-lg font-extrabold">同步到其他账号</h3>
            <p className="mt-1 text-sm text-gray-600">{item.item_title || item.item_id} · {accountName(item.cookie_id)}</p>
          </div>
          <button type="button" aria-label="关闭" onClick={onClose} className="rounded-lg p-2 hover:bg-gray-100"><X className="h-5 w-5" /></button>
        </header>
        <div className="modal-body space-y-4 text-sm">
          {!batch && (
            <>
              <label className="block space-y-1.5">
                <span className="font-bold">目标账号</span>
                <select className="ios-input w-full rounded-xl p-2.5" value={target} disabled={busy} onChange={/* 切换要发布商品的账号。 */ event => {
                  setTarget(event.target.value);
                  setError('');
                }}>
                  <option value="">{targets.length ? '请选择' : '没有可用的目标账号'}</option>
                  {targets.map(/* account 是可选的目标账号。 */ account => <option key={account.id} value={account.id}>{accountName(account.id)}</option>)}
                </select>
              </label>
              <label className="block space-y-1.5">
                <span className="font-bold">新建商品库存</span>
                <input className="ios-input w-full rounded-xl p-2.5" type="number" min={1} max={999999} step={1} placeholder="默认 1 件" value={stock} disabled={busy} onChange={/* 保存输入的库存覆盖值。 */ event => setStock(event.target.value)} />
              </label>
            </>
          )}
          {batch && row && (
            <>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 rounded-xl bg-gray-50 p-4">
                {preview?.replaces_item_id && <><dt>同步方式</dt><dd>新建商品（原关联 ID {preview.replaces_item_id} 已不在目标账号的在售或下架列表）</dd></>}
                <dt>目标账号</dt><dd className="font-bold">{accountName(row.cookie_id)}</dd>
                {preview?.target_item_id && <>
                  <dt>更新原商品</dt><dd>{preview.target_item_id}</dd>
                  <dt>当前标题</dt><dd>{preview.previous_title}</dd>
                </>}
                <dt>{preview?.target_item_id ? '同步后标题' : '商品标题'}</dt><dd>{row.title}</dd>
                <dt>价格与库存</dt><dd>¥{row.price} · {preview?.target_item_id ? '保留目标库存' : `${row.quantity} 件`}</dd>
                <dt>付款发货规则</dt><dd>{preview?.rule_name}（{preview?.rule_enabled ? '启用' : '停用'}）</dd>
                <dt>状态</dt><dd role="status">{preview?.target_item_id && row.status === 'success' ? '已更新原商品' : batchStatusText(batch.status)}{verifiedRule && ` · 已核对规则 #${verifiedRule}`}</dd>
              </dl>
              {row.item_id && <a className="font-bold text-blue-700" href={`https://www.goofish.com/item?id=${encodeURIComponent(row.item_id)}`} target="_blank" rel="noreferrer">查看闲鱼商品 {row.item_id}</a>}
              {row.error_message && <p role="alert" className="text-red-700">{row.error_message}</p>}
            </>
          )}
          {error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-red-700">{error}</p>}
        </div>
        <footer className="modal-footer flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded-xl bg-gray-100 px-4 py-2 font-bold">关闭</button>
          {!batch && <button type="button" disabled={!target || busy || (stock !== '' && (!Number.isInteger(Number(stock)) || Number(stock) < 1 || Number(stock) > 999999))} onClick={/* 读取源商品和付款发货规则。 */ () => void prepare()} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '读取中…' : '预览同步'}</button>}
          {batch?.status === 'failed' && row?.failure_kind === 'stock_permission_missing' &&
            <button type="button" disabled={busy} onClick={/* 将原任务恢复为 1 件预检。 */ () => void prepare(true)} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '更新中…' : '改为 1 件并预览'}</button>}
          {batch?.status === 'preview' && <button type="button" disabled={busy} onClick={publish} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '提交中…' : preview?.target_item_id ? '确认更新原商品' : '确认发布'}</button>}
        </footer>
      </div>
    </div>, document.body,
  );
}
