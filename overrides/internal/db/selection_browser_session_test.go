package db

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
)

// TestSelectionBrowserSession 验证加密往返、归属隔离以及并发写回冲突。
func TestSelectionBrowserSession(t *testing.T) {
	t.Setenv("XIANYU_DATA_KEY", "selection-test-only-key")
	// store 和 cleanup 管理独立的测试数据库。
	store, cleanup := newTestDB(t)
	defer cleanup()
	// ctx 是本测试的同步操作上下文。
	ctx := context.Background()
	// owner 是本地合成用户的归属标识。
	var owner int64
	// err 表示准备测试用户失败。
	// err 检查账号元数据的原始存储是否可读。
	if err := store.DB.QueryRow(`INSERT INTO users(username,email,password_hash) VALUES('selection-test','selection@example.test','test') RETURNING id`).Scan(&owner); err != nil {
		t.Fatal(err)
	}
	// err 检查初始账号凭证是否成功保存。
	if err := store.Cookies.Save(ctx, "selection-test", "unb=100; token=old", owner); err != nil {
		t.Fatal(err)
	}
	// first 是首次读取快照，此时没有可恢复状态。
	first, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "selection-test", owner)
	if err != nil || first.State != nil {
		t.Fatal("initial session unavailable")
	}
	// err 检查跨用户读取必须被拒绝。
	if _, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "selection-test", owner+1); err == nil {
		t.Fatal("foreign user received a session")
	}
	// state 模拟浏览器更新后的 Cookie、localStorage 与 IndexedDB。
	state := json.RawMessage(`{"cookies":[{"name":"token","value":"updated-private-value","domain":".goofish.com","path":"/","secure":true,"httpOnly":true,"sameSite":"Lax","expires":1999999999}],"origins":[{"origin":"https://www.goofish.com","localStorage":[{"name":"test","value":"private-storage"}],"indexedDB":[]}]}`)
	// saved 表示首次完整读取已成功写入加密元数据。
	saved, err := store.Cookies.SaveSelectionBrowserSession(ctx, first, state)
	if err != nil || !saved {
		t.Fatal("session save failed")
	}
	// raw 是数据库静态密文，不能出现任何状态内容。
	var raw string
	// err 检查账号元数据的原始存储是否可读。
	if err := store.DB.QueryRow(`SELECT metadata_json FROM cookies WHERE id='selection-test'`).Scan(&raw); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(raw, "updated-private-value") || strings.Contains(raw, "private-storage") {
		t.Fatal("browser state persisted without encryption")
	}
	// restored 是下一批读取的会话，包含网页更新的 Cookie 与存储。
	restored, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "selection-test", owner)
	if err != nil || string(restored.State) != string(state) {
		t.Fatal("state did not round trip")
	}
	// saved 和 err 验证旧批次写回被乐观并发检查拒绝。
	if saved, err := store.Cookies.SaveSelectionBrowserSession(ctx, first, state); err != nil || saved {
		t.Fatal("stale batch overwrote newer metadata")
	}
	// err 检查空结构状态被拒绝。
	if _, err := store.Cookies.SaveSelectionBrowserSession(ctx, restored, json.RawMessage(`null`)); err == nil {
		t.Fatal("invalid state accepted")
	}
	// err 检查超过单账号状态上限时被拒绝。
	if _, err := store.Cookies.SaveSelectionBrowserSession(ctx, restored, json.RawMessage(strings.Repeat(" ", 1024*1024+1))); err == nil {
		t.Fatal("oversized state accepted")
	}
	// err 检查重新登录可以保存新凭证并清除旧状态。
	if err := store.Cookies.UpdateValueOwned(ctx, "selection-test", "unb=100; token=new-login", owner); err != nil {
		t.Fatal(err)
	}
	// saved 和 err 验证重登录之前的批次无法覆盖新凭证。
	if saved, err := store.Cookies.SaveSelectionBrowserSession(ctx, restored, state); err != nil || saved {
		t.Fatal("old batch overwrote a fresh login")
	}
	// fresh 验证重新登录后旧浏览器状态已清除。
	fresh, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "selection-test", owner)
	if err != nil || fresh.State != nil {
		t.Fatal("old browser state survived a fresh login")
	}
	// err 检查合成用户可切换为停用状态。
	if _, err := store.DB.Exec(`UPDATE users SET is_active=0 WHERE id=?`, owner); err != nil {
		t.Fatal(err)
	}
	// err 检查停用用户不可再读取账号凭证。
	if _, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "selection-test", owner); err == nil {
		t.Fatal("inactive user received credentials")
	}
	// saved 和 err 验证停用用户无法保存浏览器状态。
	if saved, err := store.Cookies.SaveSelectionBrowserSession(ctx, fresh, state); err != nil || saved {
		t.Fatal("inactive user updated a session")
	}
}
