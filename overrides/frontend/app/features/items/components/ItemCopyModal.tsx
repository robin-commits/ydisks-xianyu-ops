import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import type { AccountDetail, Item, ItemPublishBatchResponse } from '../api';
import { getItemPublishBatch, getShippingRules, previewItemCopy, refreshPublishingAccount, retryFailedItemPublishBatch, startItemPublishBatch } from '../api';
import { batchStatusText } from '../batchState';

/** ItemCopyBatch 包含预检和轮询响应共有的弹窗展示字段。 */
type ItemCopyBatch = Pick<ItemPublishBatchResponse, 'id' | 'status' | 'retryable' | 'updated_at'> & {
  rows: Pick<ItemPublishBatchResponse['rows'][number], 'id' | 'title' | 'price' | 'quantity' | 'cookie_id' | 'item_id' | 'status' | 'error_message' | 'failure_kind'>[];
};

// 只允许原批次中明确停在图片准备阶段的单条失败，远端结果不明时不提供重试。
function canRetryImageUpload(batch: ItemCopyBatch | undefined, target: string) {
  const row = batch?.rows[0];
  return Boolean(batch?.id.startsWith('batch_copy_') && batch.status === 'failed' && batch.retryable === 1 &&
    batch.rows.length === 1 && row && row.cookie_id === target && row.status === 'failed' &&
    row.failure_kind === 'publish' && !row.item_id &&
    /^准备发布商品失败[:：]\s*(?:解析图片上传响应失败|上传商品图片失败|图片上传响应缺少 url)/.test(row.error_message));
}

// 兼容旧版服务写进历史任务的整段网页，保留可执行的错误提示。
function copyError(message: string, retryable: boolean) {
  if (retryable) return '上次图片上传失败，商品尚未提交。请核对标题、价格和库存后重试。';
  return /<!doctype html|<html[ >]/i.test(message)
    ? '闲鱼返回了异常网页，请先核对目标账号的登录状态和商品列表。' : message;
}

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
  const retryable = canRetryImageUpload(batch, target);
  // 在预检或账号刷新期间关闭弹窗，禁止其完成后继续提交。
  const retryCheck = useRef<AbortController | null>(null);
  useEffect(() => () => retryCheck.current?.abort(), []);
  const [unconfirmed, setUnconfirmed] = useState(false);
  // poll 根据批次的运行状态控制定时查询。
  const poll = batch?.status === 'running' || batch?.status === 'canceling' || batch?.status === 'pending';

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

  /** publish 只处理当前已确认的原批次。提交后即使网络中断也只查询结果。 */
  async function publish(retry = false) {
    if (busy || !batch || unconfirmed || retryCheck.current) return;
    const controller = new AbortController();
    retryCheck.current = controller;
    setBusy(true);
    setError('');
    try {
      if (retry) {
        if (!retryable || !row) return;
        const options = { signal: controller.signal };
        const current = await getItemPublishBatch(batch.id, options);
        if (controller.signal.aborted) return;
        const latest = current.rows[0];
        if (current.id !== batch.id || !canRetryImageUpload(current, target) || !latest ||
          latest.id !== row.id || latest.title !== row.title || latest.price !== row.price ||
          latest.quantity !== row.quantity || current.updated_at !== batch.updated_at) {
          setUnconfirmed(true);
          setError('原任务已变化，未提交重试。请重新打开同步窗口核对。');
          return;
        }
        await refreshPublishingAccount(target, options);
        if (controller.signal.aborted) return;
      }
      setUnconfirmed(true);
      let accepted = false;
      try {
        if (retry) await retryFailedItemPublishBatch(batch.id);
        else await startItemPublishBatch(batch.id);
        accepted = true;
      } catch {
        // 提交可能已被接收，仅回读原批次，绝不自动补发。
        setError('提交结果暂未确认，请核对原任务状态。');
      }
      const next = await getItemPublishBatch(batch.id);
      if (next.id !== batch.id) throw new Error('未能确认原任务，请重新打开同步窗口核对。');
      setBatch(next);
      // 请求超时时，读到的可能仍是提交前的旧记录，禁止直接再次提交。
      if (accepted || next.status !== batch.status || next.updated_at !== batch.updated_at) {
        setUnconfirmed(false);
        setError('');
      }
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : '无法确认原任务状态，请重新打开同步窗口核对。');
      }
    } finally {
      retryCheck.current = null;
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
              {row.error_message && <p role="alert" className="text-red-700">{copyError(row.error_message, retryable)}</p>}
            </>
          )}
          {error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-red-700">{error}</p>}
        </div>
        <footer className="modal-footer flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded-xl bg-gray-100 px-4 py-2 font-bold">关闭</button>
          {!batch && <button type="button" disabled={!target || busy || (stock !== '' && (!Number.isInteger(Number(stock)) || Number(stock) < 1 || Number(stock) > 999999))} onClick={/* 读取源商品和付款发货规则。 */ () => void prepare()} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '读取中…' : '预览同步'}</button>}
          {batch?.status === 'failed' && row?.failure_kind === 'stock_permission_missing' &&
            <button type="button" disabled={busy} onClick={/* 将原任务恢复为 1 件预检。 */ () => void prepare(true)} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '更新中…' : '改为 1 件并预览'}</button>}
          {retryable && !unconfirmed && <button type="button" disabled={busy} onClick={() => void publish(true)} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '核对中…' : preview?.target_item_id ? '确认重试更新' : '确认重试发布'}</button>}
          {batch?.status === 'preview' && !unconfirmed && <button type="button" disabled={busy} onClick={() => void publish()} className="ios-btn-primary rounded-xl px-4 py-2 font-bold disabled:opacity-50">{busy ? '提交中…' : preview?.target_item_id ? '确认更新原商品' : '确认发布'}</button>}
        </footer>
      </div>
    </div>, document.body,
  );
}
