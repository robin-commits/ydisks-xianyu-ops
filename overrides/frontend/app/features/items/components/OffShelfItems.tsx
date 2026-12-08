import { ApiError } from '../../../../shared/http/client';
import { Archive, Box, RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { deleteOffShelfItem, getOffShelfItems, relistOffShelfItem } from '../api';

// OffShelfRow 是闲鱼已下架列表中的一个商品。
type OffShelfRow = Awaited<ReturnType<typeof getOffShelfItems>>['items'][number];

// OffShelfItemsProps 指定当前会话中选中的卖家账号。
interface OffShelfItemsProps {
  accountId: string;
  onChanged: () => void;
}

// OffShelfItems 分页展示已下架商品，并允许选择一件后确认永久删除。
export function OffShelfItems({ accountId, onChanged }: OffShelfItemsProps) {
  // page、revision 控制翻页和本页重新读取。
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  // result、loadError 是当前页的读取结果。
  const [result, setResult] = useState<Awaited<ReturnType<typeof getOffShelfItems>>>();
  const [loadError, setLoadError] = useState('');
  // selected 是用户点击的待删除商品。
  const [selected, setSelected] = useState<OffShelfRow>();
  // deleting、deleteError 是平台删除状态和反馈。
  const [operation, setOperation] = useState<'delete' | 'relist'>();
  const busy = Boolean(operation);
  const [deleteError, setDeleteError] = useState('');
  // notice 保存本次确认删除的商品名。
  const [notice, setNotice] = useState('');

  // relisted 保存已成功上架的商品及操作时所在页，避免短时间内又显示旧卡片。
  const relisted = useRef(new Map<string, { page: number; expires: number }>());

  useEffect(/* 进入页面、翻页或操作成功时只读刷新下架列表。 */ () => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    // delays 限制在目录滞后时自动回读的次数和频率。
    const delays = [3000, 8000, 20000];
    async function refresh(attempt: number) {
      try {
        const data = await getOffShelfItems(accountId, page, { signal: controller.signal, timeoutMs: 35_000 });
        if (controller.signal.aborted) return;
        const pageIDs = new Set(data.items.map(item => item.id));
        for (const [id, previousPage] of relisted.current) {
          if (Date.now() >= previousPage.expires || (previousPage.page === page && !pageIDs.has(id))) relisted.current.delete(id);
        }
        const visible = data.items.filter(item => !relisted.current.has(item.id));
        setResult({ ...data, items: visible });
        setLoadError('');
        if (visible.length !== data.items.length && attempt < delays.length) {
          timer = setTimeout(() => void refresh(attempt + 1), delays[attempt]);
        }
      } catch (cause) {
        if (controller.signal.aborted) return;
        if (relisted.current.size && attempt < delays.length) {
          timer = setTimeout(() => void refresh(attempt + 1), delays[attempt]);
        } else {
          setLoadError(cause instanceof Error ? cause.message : '读取已下架商品失败');
        }
      }
    }
    void refresh(0);
    return /* 账号和页码改变后取消旧请求和定时器。 */ () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [accountId, page, revision]);

  // loadPage 清除上一页快照并读取所选页面。
  function loadPage(nextPage: number, completedId?: string) {
    setSelected(undefined);
    if (completedId && nextPage === page) {
      setResult(current => current && { ...current, items: current.items.filter(item => item.id !== completedId) });
    } else {
      setResult(undefined);
    }
    setLoadError('');
    setDeleteError('');
    setPage(nextPage);
    setRevision(current => current + 1);
  }

  // remove 只删除列表中当前选中的那件商品。
  async function apply(action: 'delete' | 'relist') {
    if (!selected || busy) return;
    setOperation(action);
    setDeleteError('');
    try {
      let catalogNotice = '';
      if (action === 'delete') await deleteOffShelfItem(accountId, selected.id);
      else {
        try {
          await relistOffShelfItem(accountId, selected.id);
        } catch (cause) {
          if (!(cause instanceof ApiError) || cause.code !== 'catalog_refresh_failed') throw cause;
          catalogNotice = '，Ydisks 商品目录更新失败，请同步商品列表';
        }
        relisted.current.set(selected.id, { page, expires: Date.now() + 60_000 });
      }
      setNotice(`${action === 'delete' ? '已删除' : '已重新上架'}「${selected.title || selected.id}」${catalogNotice}`);
      loadPage(result?.items.length === 1 && page > 1 ? page - 1 : page, selected.id);
      onChanged();
    } catch (cause) {
      setDeleteError(cause instanceof Error ? cause.message : '闲鱼未确认操作结果');
    } finally {
      setOperation(undefined);
    }
  }

  return (
    <section aria-label="已下架商品" className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
      {notice && <p role="status" className="border-b border-emerald-100 bg-emerald-50 px-5 py-3 text-sm text-emerald-800">{notice}</p>}
      {loadError ? (
        <div className="space-y-3 p-6">
          <p role="alert" className="text-sm text-red-700">{loadError}</p>
          <button type="button" onClick={/* 重试当前页读取。 */ () => loadPage(page)} className="inline-flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold"><RefreshCw className="h-4 w-4" />重试</button>
        </div>
      ) : !result ? (
        <p role="status" className="px-5 py-10 text-center text-sm text-slate-500">正在读取已下架商品…</p>
      ) : result.items.length === 0 ? (
        <div className="flex flex-col items-center gap-2 px-5 py-12 text-sm text-slate-500">
          <Archive className="h-6 w-6 text-slate-400" />
          {page === 1 ? '当前账号暂无已下架商品' : '本页暂无已下架商品'}
        </div>
      ) : (
        <ul className="divide-y divide-slate-100">
          {result.items.map(/* item 是当前页可选择的下架商品。 */ item => (
            <li key={item.id}>
              <label className="flex cursor-pointer items-center gap-3 px-4 py-3 has-[:checked]:bg-sky-50 hover:bg-slate-50 sm:gap-4 sm:px-5">
                <input type="radio" name="off-shelf-item" checked={selected?.id === item.id} disabled={busy}
                  onChange={/* 选择待删除商品。 */ () => { setSelected(item); setDeleteError(''); }} />
                <span className="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-slate-100 text-slate-400">
                  {item.image ? <img src={item.image} alt="" loading="lazy" className="h-full w-full object-cover" /> : <Box className="h-5 w-5" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold text-slate-900">{item.title || '未命名商品'}</span>
                  <span className="mt-1 block break-all text-xs text-slate-500">{[item.price, item.reason, item.id].filter(Boolean).join(' · ')}</span>
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {result && (selected || page > 1 || result.has_more) && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-4 py-3 sm:px-5">
          <div className="flex items-center gap-2 text-sm text-slate-600">
            {(page > 1 || result.has_more) && <>
              <button type="button" disabled={busy || page === 1} onClick={/* 返回上一页。 */ () => loadPage(page - 1)} className="rounded-md px-2 py-1 hover:bg-slate-100 disabled:opacity-40">上一页</button>
              <span>第 {page} 页</span>
              <button type="button" disabled={busy || !result.has_more} onClick={/* 打开下一页。 */ () => loadPage(page + 1)} className="rounded-md px-2 py-1 hover:bg-slate-100 disabled:opacity-40">下一页</button>
            </>}
          </div>
          {selected && <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={/* 通过当前账号重新上架选中商品。 */ () => void apply('relist')}
              className="ios-btn-primary rounded-lg px-4 py-2 text-sm font-semibold disabled:opacity-50">
              {operation === 'relist' ? '正在上架…' : '重新上架'}
            </button>
            <button type="button" disabled={busy}
              onClick={/* 确认选中商品后永久删除。 */ () => { if (window.confirm(`永久删除「${selected.title || '未命名商品'}」（${selected.id}）？该操作也会清理关联发货规则。`)) void apply('delete'); }}
              className="rounded-lg border border-red-200 px-4 py-2 text-sm font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50">
              {operation === 'delete' ? '正在删除…' : '永久删除所选商品'}
            </button>
          </div>}
        </div>
      )}
      {deleteError && <p role="alert" className="border-t border-red-100 bg-red-50 px-5 py-3 text-sm text-red-700">{deleteError}</p>}
    </section>
  );
}
