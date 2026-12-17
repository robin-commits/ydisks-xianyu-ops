import { useEffect, useRef, type CompositionEvent, type KeyboardEvent } from 'react';

// 部分输入法会先发出 compositionend，再转发同一次回车。仅在未松键的短间隔内屏蔽它。
const commitEnterWindowMs = 60;

// useChatComposerKeys 区分确认输入法候选和发送草稿，避免把仍在组词的文字发给买家。
export function useChatComposerKeys(accountID: string, chatID: string, send: () => void) {
  // 事件可能发生在同一轮渲染中，使用 ref 立即同步组词状态和提交时间。
  const composing = useRef(false);
  const committedAt = useRef<number | null>(null);

  // 重置后不把失焦或切换会话前的按键带入下一条消息。
  function reset() {
    composing.current = false;
    committedAt.current = null;
  }
  useEffect(reset, [accountID, chatID]);

  // 保留输入法自身的默认选词行为。键码 229 覆盖未正确标记 isComposing 的输入法。
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== 'Enter' || event.shiftKey) return;
    if (composing.current || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    // 只消费一次确认按键，避免影响用户随后正常发送。
    const ended = committedAt.current;
    committedAt.current = null;
    if (event.repeat || (ended !== null && event.timeStamp >= ended && event.timeStamp - ended < commitEnterWindowMs)) return;
    send();
  }

  return {
    onKeyDown,
    // 进入新的候选输入时丢弃上一次提交时间。
    onCompositionStart() {
      composing.current = true;
      committedAt.current = null;
    },
    // 浏览器可能仍会为本次确认派发一个普通回车。
    onCompositionEnd(event: CompositionEvent<HTMLTextAreaElement>) {
      composing.current = false;
      committedAt.current = event.timeStamp;
    },
    // 松键后再次按回车属于独立操作，即使两次按键相隔很短也应允许发送。
    onKeyUp() {
      committedAt.current = null;
    },
    onBlur: reset,
  };
}
