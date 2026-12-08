import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, X } from 'lucide-react';
import { getSellerItemContent, saveSellerItemContent, type Item, type SellerItemFields } from '../api';

type Detail = Awaited<ReturnType<typeof getSellerItemContent>>;
type Category = NonNullable<Detail['category_options']>[number];
type Field = keyof SellerItemFields;
const fieldNames = {title: '标题', description: '描述', price: '价格'} as const;
const fields = Object.keys(fieldNames) as Field[];
const cacheLifetime = 5 * 60_000;
const previewFreshness = 30_000;
type Options = { revision?: string; values: Category[]; expires: number };
export type SellerEditorPreview = { detail: Detail; checkedAt: number; options?: Options };

// sameField 比较目录和线上价格时忽略金额末尾的零。
function sameField(field: Field, left: string | undefined, right: string | undefined) {
  if (field === 'price' && left && right && /^\d+(\.\d{1,2})?$/.test(left) && /^\d+(\.\d{1,2})?$/.test(right)) {
    const cents = (price: string) => {
      const [yuan, fraction = ''] = price.split('.');
      return (yuan + fraction.padEnd(2, '0')).replace(/^0+(?=\d)/, '');
    };
    return cents(left) === cents(right);
  }
  return left === right;
}

// SellerItemEditor 从闲鱼读取可编辑字段，并在服务端核对保存结果后关闭弹窗。
export function SellerItemEditor({ item, previews, onClose, onSaved }: {
  item: Item; previews: WeakMap<Item, SellerEditorPreview>; onClose: () => void; onSaved: () => void;
}) {
  // 同页同一张卡片可复用已核对的资料。切换账号、刷新列表或离开页面会隔离缓存。
  const [preview] = useState(() => {
    const entry = previews.get(item);
    return entry && entry.checkedAt + cacheLifetime > Date.now() ? entry : undefined;
  });
  // 短时间重开查看时用最近的快照，开始修改或快照满 30 秒再核对闲鱼。
  const [checkNow, setCheckNow] = useState(() => !preview || Date.now() - preview.checkedAt >= previewFreshness);
  const [source, setSource] = useState<Detail>();
  const base = source ?? preview?.detail;
  const displayed = {
    title: base?.title ?? (item.item_title || undefined),
    description: base?.description ?? (item.item_description || undefined),
    price: base?.price ?? (item.item_price?.replace(/^[¥￥]\s*/, '').trim() || undefined),
  };
  // 仅记录改过的字段及用户开始编辑时的原值，后台回读可更新其他字段。
  const [edits, setEdits] = useState<Partial<Record<Field, { original: string; value: string }>>>({});
  const draft: SellerItemFields = {
    title: edits.title?.value ?? displayed.title ?? '',
    description: edits.description?.value ?? displayed.description ?? '',
    price: edits.price?.value ?? displayed.price ?? '',
  };
  const conflicts = source ? fields.filter(field => {
    const edit = edits[field];
    return edit && !sameField(field, edit.value, source[field]) && (
      !sameField(field, edit.original, source[field]) || (field === 'price' && source.multi_spec));
  }) : [];

  function editField(field: Field, value: string) {
    setCheckNow(true);
    setEdits(previous => {
      const next = { ...previous };
      if (value === displayed[field]) delete next[field];
      else next[field] = { original: previous[field]?.original ?? displayed[field] ?? '', value };
      return next;
    });
  }

  function resolveField(field: Field, keepDraft: boolean) {
    if (!source) return;
    setEdits(previous => {
      const next = { ...previous };
      if (keepDraft && next[field]) next[field] = {...next[field], original: source[field]};
      else delete next[field];
      return next;
    });
  }

  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const [needsRead, setNeedsRead] = useState(false);
  const submitting = useRef(false);
  // target 是用户明确点选的闲鱼类目，打开时沿用线上类目。
  const [selection, setSelection] = useState<{option: Category; revision?: string}>();
  const target = selection?.option;
  const staleSelection = Boolean(source && selection && selection.revision !== source.category_revision);
  const [categoryOpen, setCategoryOpen] = useState(false);
  const [options, setOptions] = useState<Options | undefined>(() => {
    const list = preview?.options;
    return list && list.expires > Date.now() ? list : undefined;
  });
  const categoryOptions = options?.revision === base?.category_revision ? options?.values : undefined;
  const [categoryError, setCategoryError] = useState('');
  const categoryRequest = useRef<AbortController | undefined>(undefined);
  const categoryButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!checkNow && preview) {
      const timer = setTimeout(() => setCheckNow(true), Math.max(0, preview.checkedAt + previewFreshness - Date.now()));
      return () => clearTimeout(timer);
    }
    const controller = new AbortController();
    setSource(undefined);
    setError('');
    setNeedsRead(false);
    setCategoryError('');
    getSellerItemContent(item.cookie_id, item.item_id, controller.signal, false).then(data => {
      if (controller.signal.aborted) return;
      setSource(data);
      const cached = previews.get(item)?.options;
      const validOptions = cached && cached.revision === data.category_revision && cached.expires > Date.now() ? cached : undefined;
      setOptions(validOptions);
      previews.set(item, { detail: data, checkedAt: Date.now(), options: validOptions });
    }).catch(cause => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '读取闲鱼商品资料失败');
    });
    return () => {
      controller.abort();
      categoryRequest.current?.abort();
      categoryRequest.current = undefined;
    };
  }, [item, previews, revision, checkNow, preview]);

  // loadCategories 首次展开时读取卖家推荐。同一弹窗再次展开可直接复用结果。
  const loadCategories = useCallback(async () => {
    if (!source?.category_id || categoryOptions || categoryRequest.current) return;
    const controller = new AbortController();
    categoryRequest.current = controller;
    setCategoryError('');
    try {
      const fresh = await getSellerItemContent(item.cookie_id, item.item_id, controller.signal, true, source.category_revision);
      if (controller.signal.aborted) return;
      if (source.category_revision && fresh.category_revision && source.category_revision !== fresh.category_revision) {
        setCategoryError('商品资料已更新，请重新打开编辑窗口核对类目');
      } else if (fresh.category_unavailable) {
        setCategoryError('闲鱼暂未返回推荐类目');
      } else {
        const values = (fresh.category_options ?? []).filter(option =>
          option.channel_cat_id && (source.channel_cat_id ? option.channel_cat_id !== source.channel_cat_id : option.cat_id !== source.category_id));
        const list = {revision: source.category_revision, values, expires: Date.now() + cacheLifetime};
        setOptions(list);
        const cached = previews.get(item);
        if (cached && list.revision && cached.detail.category_revision === list.revision) cached.options = list;
      }
    } catch (cause) {
      if (!controller.signal.aborted) setCategoryError(cause instanceof Error ? cause.message : '读取推荐类目失败');
    } finally {
      if (categoryRequest.current === controller) categoryRequest.current = undefined;
    }
  }, [source, categoryOptions, item, previews]);

  useEffect(() => {
    if (categoryOpen && source && !categoryOptions && !categoryError) void loadCategories();
  }, [categoryOpen, source, categoryOptions, categoryError, loadCategories]);

  // selectCategory 允许选择推荐类目，也可以恢复商品的原类目。
  function selectCategory(option?: Category) {
    if (option) setCheckNow(true);
    setSelection(option ? {option, revision: base?.category_revision} : undefined);
    setCategoryOpen(false);
    categoryButton.current?.focus();
  }

  // save 把原值一起传给后台，失败时保留草稿和平台反馈。
  async function save() {
    if (!source || submitting.current || needsRead || conflicts.length || staleSelection) return;
    submitting.current = true;
    setSaving(true);
    setError('');
    try {
      previews.delete(item);
      await saveSellerItemContent(item.cookie_id, item.item_id,
        { title: source.title, description: source.description, price: source.price }, draft, target ? {expected_id:source.category_id, expected_channel_id:source.channel_cat_id, target} : undefined);
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '闲鱼修改结果待核对');
      // 对于结果未知或并发冲突，先回读最新资料；校验错误可以在原草稿上纠正。
      setNeedsRead(!(cause && typeof cause === 'object' && 'status' in cause && (cause.status === 400 || cause.status === 422)));
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  }

  const changed = source && (draft.title !== source.title || draft.price !== source.price || draft.description !== source.description || Boolean(target));
  const inputClass = 'mt-1 block w-full ios-input px-4 py-2.5 rounded-xl';
  return <div className="modal-overlay-centered">
    <section role="dialog" aria-modal="true" aria-labelledby="seller-item-editor-title" className="modal-container" style={{maxWidth: '560px'}}>
      <div className="modal-header flex items-center justify-between">
        <div><h3 id="seller-item-editor-title" className="text-xl font-extrabold">编辑闲鱼商品</h3>
          <p className="mt-1 text-xs text-gray-500">商品 ID {item.item_id}</p></div>
        <button type="button" aria-label="关闭编辑" disabled={saving} onClick={onClose} className="p-2 rounded-xl hover:bg-gray-100"><X className="w-5 h-5" /></button>
      </div>
      <div className="modal-body space-y-4">
        {checkNow && !source && !error && <p role="status" className="text-sm text-slate-600">正在核对闲鱼上的最新资料…</p>}
        <fieldset disabled={saving || needsRead} className="space-y-3 text-sm">
          <label className="block">商品标题<input className={inputClass} disabled={displayed.title === undefined} value={draft.title} onChange={e => editField('title', e.target.value)} /></label>
          <label className="block">商品描述<textarea rows={6} className={inputClass} disabled={displayed.description === undefined} placeholder={displayed.description === undefined ? '等待读取闲鱼描述' : undefined} value={draft.description} onChange={e => editField('description', e.target.value)} /></label>
          <label className="block">{(base?.multi_spec ?? item.is_multi_spec) ? '价格（多规格商品按规格定价）' : '价格（元）'}<input inputMode="decimal" disabled={displayed.price === undefined} readOnly={Boolean(base?.multi_spec ?? item.is_multi_spec)} className={inputClass} value={draft.price} onChange={e => editField('price', e.target.value)} /></label>
          <div onKeyDown={event => {
            if (event.key === 'Escape' && categoryOpen) {
              event.preventDefault();
              setCategoryOpen(false);
              categoryButton.current?.focus();
            }
          }}>
            <label htmlFor="seller-category">商品类目</label>
            <button id="seller-category" ref={categoryButton} type="button" disabled={Boolean(base && !base.category_id)}
              aria-expanded={categoryOpen} aria-controls="seller-category-options"
              className={inputClass + ' flex items-center justify-between text-left'}
              onClick={() => {
                setCategoryOpen(!categoryOpen);
                if (!categoryOpen && !categoryOptions) setCheckNow(true);
              }}>
              {target?.cat_name || base?.category || (base ? '闲鱼未提供当前类目' : '等待读取')}
              <ChevronDown aria-hidden="true" className="h-4 w-4 text-slate-500" />
            </button>
            {categoryOpen && <div id="seller-category-options" className="mt-1 rounded-xl border border-slate-200 p-2">
              <p className="px-2 py-1 text-xs text-slate-500">闲鱼为这件商品推荐的类目</p>
              {categoryError ? <p role="status" className="px-2 py-2 text-sm">{categoryError}。{' '}
                <button type="button" className="underline" onClick={() => void loadCategories()}>重新读取类目</button></p>
                : categoryOptions === undefined ? <p role="status" className="px-2 py-2">{source ? (source.category_id ? '正在读取推荐类目…' : '闲鱼未提供当前类目') : '正在读取商品类目…'}</p>
                : <div className="max-h-48 overflow-y-auto">
                  <button type="button" aria-pressed={!target} onClick={() => selectCategory()}
                    className="block w-full rounded-lg px-2 py-2 text-left hover:bg-slate-100 aria-pressed:bg-slate-100">{base?.category || '保留原类目'}（原类目）</button>
                  {categoryOptions.map(option => <button key={option.channel_cat_id} type="button" aria-pressed={target?.channel_cat_id === option.channel_cat_id}
                    onClick={() => selectCategory(option)} className="block w-full rounded-lg px-2 py-2 text-left hover:bg-slate-100 aria-pressed:bg-slate-100">{option.cat_name}</button>)}
                  {categoryOptions.length === 0 && <p className="px-2 py-1 text-slate-500">闲鱼未推荐其他类目</p>}
                </div>}
            </div>}
          </div>
        </fieldset>
        {conflicts.map(field => <div key={field} role="alert" className="rounded-lg bg-amber-50 p-3 text-sm">
          <p>{field === 'price' && source?.multi_spec ? '闲鱼确认这件商品按规格定价。' : '闲鱼上的' + fieldNames[field] + '已更新。'}
            当前值为 <span className="whitespace-pre-wrap break-words">{source?.[field] || '（空）'}</span></p>
          <div className="mt-2 flex gap-4">
            <button type="button" className="underline" onClick={() => resolveField(field, false)}>使用闲鱼当前值</button>
            {!(field === 'price' && source?.multi_spec) && <button type="button" className="underline" onClick={() => resolveField(field, true)}>保留我的修改</button>}
          </div>
        </div>)}
        {staleSelection && <p role="alert" className="text-sm text-amber-800">商品资料已更新，请重新选择类目。{' '}
          <button type="button" className="underline" onClick={() => selectCategory()}>使用当前类目</button></p>}
        {error && <div><p role="alert" className="text-sm text-red-700">{error}</p>
          <button type="button" disabled={saving} className="mt-2 text-sm underline" onClick={() => setRevision(n => n + 1)}>重新读取闲鱼商品资料</button></div>}
      </div>
      <div className="modal-footer"><button type="button" disabled={!changed || !draft.title.trim() || saving || needsRead || conflicts.length > 0 || staleSelection} onClick={() => void save()}
        className="w-full ios-btn-primary px-6 py-3 rounded-xl font-bold disabled:opacity-50">{saving ? '正在保存并核对…' : '保存到闲鱼'}</button></div>
    </section>
  </div>;
}
