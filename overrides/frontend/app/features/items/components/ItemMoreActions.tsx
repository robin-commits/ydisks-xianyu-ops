import { ChevronDown, Plus } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';

// ItemMoreActions 提供手工登记入口，菜单项在真正点击后才关闭。
export function ItemMoreActions({ onRegister }: { onRegister: () => void }) {
  const [open, setOpen] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    // 外部指针按下或键盘焦点移出时收起。按钮之间的临时失焦仍允许点击完成。
    function closeOutside(event: Event) {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener('pointerdown', closeOutside, true);
    document.addEventListener('focusin', closeOutside);
    return () => {
      document.removeEventListener('pointerdown', closeOutside, true);
      document.removeEventListener('focusin', closeOutside);
    };
  }, [open]);

  return <div ref={wrapper} className="relative" onKeyDown={event => {
    if (open && event.key === 'Escape') {
      event.preventDefault();
      setOpen(false);
      trigger.current?.focus();
    }
  }}>
    <button ref={trigger} type="button" aria-expanded={open} aria-controls={panelId}
      onClick={() => setOpen(current => !current)}
      className="inline-flex h-10 w-full items-center justify-center gap-1.5 rounded-lg px-3 text-sm font-semibold text-slate-600 hover:bg-slate-100">
      更多<ChevronDown aria-hidden="true" className="h-4 w-4" />
    </button>
    {open && <div id={panelId} className="absolute right-0 z-30 mt-1 w-max rounded-lg border border-slate-200 bg-white p-1 shadow-md">
      <button type="button" onClick={() => { setOpen(false); onRegister(); }}
        className="flex items-center gap-2 rounded-md px-3 py-2 text-sm text-slate-700 hover:bg-slate-50">
        <Plus aria-hidden="true" className="h-4 w-4" />按闲鱼 ID 手工登记
      </button>
    </div>}
  </div>;
}
