// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useCurrentAccount } from './useCurrentAccount';

// settings 使用可控响应验证初次加载、顺序保存和失败恢复。
const settings = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn() }));
vi.mock('../../shared/accounts/currentAccount', () => ({ getCurrentAccount: settings.get, saveCurrentAccount: settings.save }));
beforeEach(() => {
  settings.get.mockReset().mockResolvedValue('first');
  settings.save.mockReset().mockResolvedValue(undefined);
});
afterEach(() => cleanup());

it('等待服务端选择后才开放页面，重挂载恢复已保存选择', async () => {
  let finish: (value: string) => void = () => {};
  settings.get.mockImplementationOnce(() => new Promise<string>(resolve => { finish = resolve; }));
  const page = renderHook(() => useCurrentAccount());
  expect(page.result.current.ready).toBe(false);
  await act(async () => finish('second'));
  expect(page.result.current.account).toBe('second');
  expect(settings.save).not.toHaveBeenCalled();
  act(() => page.result.current.select('third'));
  await waitFor(() => expect(settings.save).toHaveBeenCalledWith('third'));
  page.unmount();
  settings.get.mockResolvedValueOnce('third');
  const next = renderHook(() => useCurrentAccount());
  await waitFor(() => expect(next.result.current.account).toBe('third'));
});

it('快速选择跳过未发出的旧值，并按顺序等待在途写入', async () => {
  let finish: () => void = () => {};
  settings.save.mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve; }));
  const page = renderHook(() => useCurrentAccount());
  await waitFor(() => expect(page.result.current.ready).toBe(true));
  act(() => page.result.current.select('second'));
  await waitFor(() => expect(settings.save).toHaveBeenCalledTimes(1));
  act(() => { page.result.current.select('third'); page.result.current.select('fourth'); });
  expect(page.result.current.account).toBe('fourth');
  expect(settings.save).toHaveBeenCalledTimes(1);
  await act(async () => finish());
  await waitFor(() => expect(settings.save.mock.calls.map(call => call[0])).toEqual(['second', 'fourth']));
});

it('读取与保存失败均可重试，旧保存失败不会覆盖新选择', async () => {
  settings.get.mockRejectedValueOnce(new Error('读取失败'));
  const page = renderHook(() => useCurrentAccount());
  await waitFor(() => expect(page.result.current.error).toContain('读取失败'));
  expect(page.result.current.ready).toBe(false);
  act(() => page.result.current.retry());
  await waitFor(() => expect(page.result.current.ready).toBe(true));
  settings.save.mockRejectedValueOnce(new Error('保存失败'));
  act(() => page.result.current.select('second'));
  await waitFor(() => expect(page.result.current.error).toContain('保存失败'));
  act(() => page.result.current.retry());
  await waitFor(() => expect(page.result.current.error).toBe(''));
  expect(settings.save).toHaveBeenLastCalledWith('second');
});

it('卸载取消读取且不会提交尚未开始的账号保存', async () => {
  let finish: (value: string) => void = () => {};
  settings.get.mockImplementationOnce(() => new Promise<string>(resolve => { finish = resolve; }));
  const page = renderHook(() => useCurrentAccount());
  const signal = settings.get.mock.calls[0][0].signal as AbortSignal;
  page.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => finish('late'));
  expect(settings.save).not.toHaveBeenCalled();
});
