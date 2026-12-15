import { useCallback, useEffect, useRef, useState } from 'react';
import { getCurrentAccount, saveCurrentAccount } from '../../shared/accounts/currentAccount';

// useCurrentAccount 在应用壳保留三页共用选择，串行写入避免快速切换后旧值覆盖新值。
export function useCurrentAccount() {
  // account 是立即展示的当前选择，ready 阻止默认账号抢先覆盖尚未读回的设置。
  const [account, setAccount] = useState('');
  // ready 在成功读取用户设置后才开放依赖当前账号的页面。
  const [ready, setReady] = useState(false);
  // error 显示读取或保存失败，允许用户重试同一选择。
  const [error, setError] = useState('');
  // reload 只用于重试初次读取失败。
  const [reload, setReload] = useState(0);
  // current 在回调稳定的情况下记录最近的本地选择。
  const current = useRef('');
  // mounted 阻止已卸载应用壳接收写入结果。
  const mounted = useRef(false);
  // revision 标记最新选择，旧保存结果只能完成写入而不能修改页面状态。
  const revision = useRef(0);
  // writes 将同一会话的保存操作串行化。
  const writes = useRef(Promise.resolve());

  useEffect(/* 初次读取与重试都受本次 effect 的生命周期保护。 */ () => {
    mounted.current = true;
    // cancelled 屏蔽 StrictMode 或重试留下的过期响应。
    let cancelled = false;
    // controller 在卸载时取消尚未完成的设置读取。
    const controller = new AbortController();
    getCurrentAccount({ signal: controller.signal }).then(/* saved 是服务端的非敏感选择。 */ saved => {
      if (cancelled) return;
      current.current = saved;
      setAccount(saved);
      setReady(true);
      setError('');
    }).catch(/* cause 是本次读取失败原因，取消无需提示。 */ cause => {
      if (!cancelled) setError('当前账号读取失败，' + String(cause));
    });
    return /* 页面卸载或读取重试时屏蔽旧响应。 */ () => {
      cancelled = true;
      mounted.current = false;
      controller.abort();
    };
  }, [reload]);

  // persist 只提交最新待写选择，已开始的请求完成后才会写入下一次选择。
  const persist = useCallback((/* selected 是已校验的归属账号标识。 */ selected: string) => {
    // version 将保存结果绑定到本次用户选择。
    const version = ++revision.current;
    writes.current = writes.current.then(/* 之前的写入完成后检查是否仍需保存。 */ async () => {
      if (!mounted.current || version !== revision.current) return;
      try {
        await saveCurrentAccount(selected);
        if (mounted.current && version === revision.current) setError('');
      } catch (cause) {
        if (mounted.current && version === revision.current) setError('当前账号保存失败，' + String(cause));
      }
    });
  }, []);

  // select 同步更新三页的当前选择，并在后台顺序持久化。
  const select = useCallback((/* selected 是页面确认有效的当前账号。 */ selected: string) => {
    if (current.current === selected) return;
    current.current = selected;
    setAccount(selected);
    persist(selected);
  }, [persist]);

  // retry 根据当前阶段重新读取设置或重新保存用户最后选择。
  const retry = () => {
    setError('');
    if (ready) persist(current.current);
    else setReload(/* previous 是此前发起读取重试的次数。 */ previous => previous + 1);
  };
  return { account, ready, error, select, retry };
}
