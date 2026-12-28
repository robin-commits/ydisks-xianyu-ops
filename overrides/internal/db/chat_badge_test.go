package db

import (
	"context"
	"testing"
)

// TestChatBadgeReplay 用模拟会话重放红点，验证账号隔离、消息证据及删除边界。
func TestChatBadgeReplay(t *testing.T) {
	// store、cleanup 管理测试独占的 SQLite 数据库及其生命周期。
	store, cleanup := newTestDB(t)
	defer cleanup()
	// ctx 用于贯穿入库、同步和会话分页读取。
	ctx := context.Background()
	// owner、account 是当前测试用户及其第一个账号。
	owner, account := seedAccount(t, store)
	// other 模拟会话标识相同但尚未下载消息的另一个账号。
	const other = "other-chat-account"
	// err 表示建立隔离账号的失败原因。
	if err := store.Cookies.CreateOwned(ctx, other, "fake-session", owner); err != nil {
		t.Fatal(err)
	}
	// session 代表一个收到多张交易卡片的会话。
	session := ChatSession{CookieID: account, ChatID: "same-chat"}
	// save 将消息按实时或历史路径写入，忽略重复键将使测试失效。
	save := func(message ChatMessage, live bool) {
		t.Helper()
		// inserted、err 校验模拟消息真实落库且未被去重。
		if _, inserted, err := store.Chats.SaveMessage(ctx, session, message, live); err != nil || !inserted {
			t.Fatalf("保存模拟消息 %v %v", inserted, err)
		}
	}
	// syncBadge 模拟同一账号的平台摘要合并和权威时间同步，随后核对实际列表。
	syncBadge := func(id, summary string, at int64, remote, want int) {
		t.Helper()
		// snapshot 仅替换这次从平台读到的账号、时间、摘要和红点。
		snapshot := session
		snapshot.CookieID, snapshot.LastMessage, snapshot.LastMessageAt, snapshot.UnreadCount = id, summary, at, remote
		// err 表示合并平台摘要时的数据库错误。
		if err := store.Chats.UpsertSession(ctx, snapshot); err != nil {
			t.Fatal(err)
		}
		// err 表示同步本次平台未读数失败。
		if err := store.Chats.SyncSessionSummary(ctx, id, snapshot.ChatID, summary, at, at, remote); err != nil {
			t.Fatal(err)
		}
		// rows、err 表示当前用户在该账号下可见的会话及读取结果。
		rows, err := store.Chats.ListSessions(ctx, owner, id, 10)
		if err != nil || len(rows) != 1 || rows[0].UnreadCount != want {
			t.Fatalf("账号 %s 时间 %d 预期未读 %d，实际 %+v %v", id, at, want, rows, err)
		}
	}
	save(ChatMessage{MessageKey: "payment", Direction: "incoming", MessageType: "system", Content: "已付款", SentAt: 100}, false)
	save(ChatMessage{MessageKey: "delivery", Direction: "outgoing", MessageType: "text", Status: "sent", Content: "已发送", SentAt: 150}, false)
	save(ChatMessage{MessageKey: "shipped", Direction: "incoming", MessageType: "system", Content: "[你已发货]", SentAt: 200}, false)
	// replay 在独立的摘要合并阶段模拟后续同步尚未完成的读取。
	replay := session
	replay.LastMessage, replay.LastMessageAt, replay.UnreadCount = "[你已发货]", 200, 2
	// err 表示仅合并摘要时发生的存储错误。
	if err := store.Chats.UpsertSession(ctx, replay); err != nil {
		t.Fatal(err)
	}
	// page、pageErr 验证聊天分页在权威时间同步之前也不会短暂恢复红点。
	page, pageErr := store.Chats.ListSessionPage(ctx, owner, account, nil, 10)
	if pageErr != nil || len(page.Sessions) != 1 || page.Sessions[0].UnreadCount != 0 {
		t.Fatalf("合并后分页异常 %+v %v", page, pageErr)
	}
	syncBadge(other, "[你已发货]", 200, 1, 1)
	syncBadge(account, "[你已发货]", 200, 1, 0)
	syncBadge(account, "[你已发货]", 200, 2, 0)
	syncBadge(account, "[你已发货]", 200, 3, 3)
	syncBadge(account, "另一条消息", 200, 1, 1)
	syncBadge(account, "[你已发货]", 200, 2, 0)
	save(ChatMessage{MessageKey: "late", Direction: "incoming", MessageType: "text", Content: "询问", SentAt: 190}, true)
	syncBadge(account, "[你已发货]", 200, 1, 1)
	// err 表示用户在本地读完真实买家消息时出现的错误。
	if err := store.Chats.MarkRead(ctx, owner, account, session.ChatID); err != nil {
		t.Fatal(err)
	}
	syncBadge(account, "[你已发货]", 200, 2, 0)
	syncBadge(account, "[你已发货]", 201, 1, 1)
	save(ChatMessage{MessageKey: "new", Direction: "incoming", MessageType: "text", Content: "新消息", SentAt: 202}, true)
	syncBadge(account, "新消息", 202, 1, 1)
	// err 表示用户再次确认阅读后的持久化结果。
	if err := store.Chats.MarkRead(ctx, owner, account, session.ChatID); err != nil {
		t.Fatal(err)
	}
	syncBadge(account, "新消息", 202, 1, 0)
	// err 用于确认历史清空前的消息不再解释平台红点。
	if _, err := store.DB.ExecContext(ctx, "UPDATE chat_sessions SET messages_cleared_at=? WHERE cookie_id=?", 201, account); err != nil {
		t.Fatal(err)
	}
	syncBadge(account, "新消息", 202, 2, 2)
	syncBadge(account, "新消息", 202, 0, 0)
	// 只有对方读了我的回复，不能证明我已阅读他的上一条来信。
	save(ChatMessage{MessageKey: "query", Direction: "incoming", MessageType: "text", Content: "咨询", SentAt: 250}, true)
	save(ChatMessage{MessageKey: "response", Direction: "outgoing", SenderID: account, Status: "sent", MessageType: "text", Content: "答复", SentAt: 300}, false)
	syncBadge(account, "答复", 300, 1, 1)
	// err 表示用户确认已读后的持久化错误。
	if err := store.Chats.MarkRead(ctx, owner, account, session.ChatID); err != nil {
		t.Fatal(err)
	}
	syncBadge(account, "答复", 300, 1, 0)
	syncBadge(account, "答复", 300, 1, 0)
	save(ChatMessage{MessageKey: "later", Direction: "incoming", MessageType: "text", Content: "追问", SentAt: 320}, true)
	syncBadge(account, "追问", 320, 1, 1)
}
