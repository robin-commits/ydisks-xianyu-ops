// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { useState } from 'react';
import { useChatComposerKeys } from './composerKeys';

// 输入框使用与聊天页一致的受控草稿，发送动作只写入测试替身。
function Composer({ send, chat = 'first' }: { /** 收集测试发送的完整文字。 */ send: (value: string) => void; /** 模拟切换对话。 */ chat?: string }) {
  // 受控草稿会在输入候选时多次变化。
  const [draft, setDraft] = useState('');
  // 复用真实聊天输入框的所有键盘事件。
  const keys = useChatComposerKeys('shop', chat, /* 收集当前草稿。 */ () => send(draft));
  return <textarea value={draft} onChange={/* 更新可见输入内容。 */ event => setDraft(event.target.value)} {...keys} />;
}

afterEach(cleanup);

// 普通回车不携带输入法标志。
const enter = { key: 'Enter', code: 'Enter', keyCode: 13 };

test('输入 SQLBot 并确认拼音后不误发，第二次回车只发一次完整消息', /* 覆盖组词过程中的回车和连续按键。 */ () => {
  // 仅记录模拟发送，不发起网络请求。
  const send = vi.fn();
  render(<Composer send={send} />);
  // 在页面实际渲染的输入框上触发键盘事件。
  const input = screen.getByRole('textbox');
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: 'SQLBotyouhua' } });
  expect(fireEvent.keyDown(input, { ...enter, isComposing: false })).toBe(true);
  fireEvent.compositionEnd(input, { data: '优化' });
  fireEvent.change(input, { target: { value: 'SQLBot优化' } });
  fireEvent.keyUp(input, enter);
  expect(send).not.toHaveBeenCalled();
  expect(fireEvent.keyDown(input, enter)).toBe(false);
  fireEvent.keyDown(input, { ...enter, repeat: true });
  expect(send).toHaveBeenCalledExactlyOnceWith('SQLBot优化');
});

test('确认英文时先结束组词再收到回车，吞掉同一次按键的发送及换行', /* 覆盖先结束候选再按键的事件顺序。 */ () => {
  // 仅记录模拟发送，不发起网络请求。
  const send = vi.fn();
  render(<Composer send={send} />);
  // 在页面实际渲染的输入框上触发键盘事件。
  const input = screen.getByRole('textbox');
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: 'SQLBot' } });
  fireEvent.compositionEnd(input, { data: 'SQLBot' });
  expect(fireEvent.keyDown(input, enter)).toBe(false);
  expect(send).not.toHaveBeenCalled();
  fireEvent.keyUp(input, enter);
  fireEvent.keyDown(input, enter);
  expect(send).toHaveBeenCalledExactlyOnceWith('SQLBot');
});

test('原生组词标志、229 键码和换行均不触发发送', /* 覆盖原生输入法标记及换行。 */ () => {
  // 仅记录模拟发送，不发起网络请求。
  const send = vi.fn();
  render(<Composer send={send} />);
  // 在页面实际渲染的输入框上触发键盘事件。
  const input = screen.getByRole('textbox');
  for (const flag /* 每组标志都应保留原生行为。 */ of [{ isComposing: true }, { keyCode: 229 }, { shiftKey: true }]) {
    expect(fireEvent.keyDown(input, { ...enter, ...flag })).toBe(true);
  }
  expect(send).not.toHaveBeenCalled();
  fireEvent.keyDown(input, enter);
  expect(send).toHaveBeenCalledTimes(1);
});

test('切换会话或失焦后解除未完成的组词状态', /* 覆盖组词中断后的其他会话。 */ () => {
  // 仅记录模拟发送，不发起网络请求。
  const send = vi.fn();
  // 用同一组件切换会话标识。
  const view = render(<Composer send={send} />);
  // 在页面实际渲染的输入框上触发键盘事件。
  const input = screen.getByRole('textbox');
  fireEvent.compositionStart(input);
  fireEvent.blur(input);
  fireEvent.keyDown(input, enter);
  fireEvent.keyUp(input, enter);
  fireEvent.compositionStart(input);
  view.rerender(<Composer send={send} chat="second" />);
  fireEvent.keyDown(input, enter);
  expect(send).toHaveBeenCalledTimes(2);
});

test('鼠标选词后没有松键事件，稍后按回车可以正常发送', /* 覆盖没有键盘确认的选词。 */ () => {
  // 仅记录模拟发送，不发起网络请求。
  const send = vi.fn();
  render(<Composer send={send} />);
  // 在页面实际渲染的输入框上触发键盘事件。
  const input = screen.getByRole('textbox');
  fireEvent.compositionStart(input);
  fireEvent.compositionEnd(input);
  // 模拟没有松键事件，超过短暂保护时间后按下回车。
  const key = new KeyboardEvent('keydown', { ...enter, bubbles: true, cancelable: true });
  Object.defineProperty(key, 'timeStamp', { value: key.timeStamp + 150 });
  fireEvent(input, key);
  expect(send).toHaveBeenCalledTimes(1);
});
