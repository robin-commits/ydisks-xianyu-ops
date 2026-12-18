import type { ChatMessage, ChatSession } from './api';

// 只保存当前标签页实际展示过的会话末条时间。旧平台红点不能覆盖这次阅读。
const storageKey = 'ydisks.chat.viewed.v1';
// viewed 的键由账号和会话共同组成，避免跨账号串用。
const viewed = new Map<string, number>();
try {
  // rows 是刷新当前标签页之前保存的记录。
  const rows: unknown = JSON.parse(sessionStorage.getItem(storageKey) || '[]');
  if (Array.isArray(rows)) {
    for (const row /* 通过校验后才允许参与未读判断。 */ of rows.slice(-128)) {
      if (Array.isArray(row) && typeof row[0] === 'string' && Number.isSafeInteger(row[1])) viewed.set(row[0], row[1]);
    }
  }
} catch { /* 隐私浏览仍可使用本页内存。 */ }

/** saveViewed 仅缓存账号、会话和时间，不保存聊天正文。 */
function saveViewed(): void {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify([...viewed]));
  } catch { /* 存储不可用时保留内存记录。 */ }
}

/** rememberViewed 以实际展示的消息为准，不使用客户端时钟或更晚返回的会话摘要。 */
export function rememberViewed(account: string, chat: string, messages: ChatMessage[]): void {
  // key 隔离不同账号名下重复的会话标识。
  const key = JSON.stringify([account, chat]);
  // latest 只随实际加载的消息向前移动。
  let latest = viewed.get(key) || 0;
  for (const message /* 必须属于正在看的会话且已实际收发。 */ of messages) {
    if (message.account_id !== account || message.chat_id !== chat || message.status === 'failed' || message.status === 'sending' || message.status === 'uncertain') continue;
    if (Number.isSafeInteger(message.sent_at)) latest = Math.max(latest, message.sent_at);
  }
  if (!latest || latest === viewed.get(key)) return;
  viewed.delete(key);
  viewed.set(key, latest);
  if (viewed.size > 128) viewed.delete(viewed.keys().next().value!);
  saveViewed();
}

/** visibleSession 只消除同一会话、同一条末消息的旧红点。 */
export function visibleSession(session: ChatSession): ChatSession {
  if (session.unread_count > 0 && session.last_message_at > 0 &&
    viewed.get(JSON.stringify([session.account_id, session.chat_id])) === session.last_message_at) {
    return { ...session, unread_count: 0 };
  }
  return session;
}

/** forgetViewed 收到新的未读推送时，即便时间戳相同也保留提醒。 */
export function forgetViewed(account: string, chat: string): void {
  if (viewed.delete(JSON.stringify([account, chat]))) saveViewed();
}
