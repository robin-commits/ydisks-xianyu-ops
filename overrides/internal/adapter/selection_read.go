package adapter

import (
	"context"
	"encoding/json"

	"xianyu-go/internal/application/selectionread"
	"xianyu-go/internal/db"
)

// SelectionReadRepository 将选品会话端口接到现有加密账号仓储，无共享可变状态。
type SelectionReadRepository struct {
	// Store 是由入口装配的现有账号及设置仓储。
	Store *db.Store
}

// AccountIDs 读取当前用户的非敏感账号摘要并保留默认顺序。
func (r SelectionReadRepository) AccountIDs(ctx context.Context, owner int64) ([]string, error) {
	// summaries 和 err 是归属账号摘要及查询结果。
	summaries, err := r.Store.Cookies.ListSummaries(ctx, owner)
	// ids 只包含稳定账号标识，避免向应用层传递持久化模型。
	ids := make([]string, 0, len(summaries))
	// summary 是本用户拥有的账号摘要。
	for _, summary := range summaries {
		ids = append(ids, summary.ID)
	}
	return ids, err
}

// DisplayOrder 读取用户保存的账号展示顺序。
func (r SelectionReadRepository) DisplayOrder(ctx context.Context, owner int64) (string, error) {
	return r.Store.UserSettings.GetForUser(ctx, owner, "account_display_order")
}

// CurrentAccount 读取三个业务页面共用的账号选择，不加载账号凭证。
func (r SelectionReadRepository) CurrentAccount(ctx context.Context, owner int64) (string, error) {
	return r.Store.UserSettings.GetForUser(ctx, owner, "current_account")
}

// LoadSession 加载带原始密文快照的账号会话，由数据库层复核归属和启用状态。
func (r SelectionReadRepository) LoadSession(ctx context.Context, id string, owner int64) (selectionread.Session, error) {
	// snapshot 和 err 是短生命周期凭证快照及读取结果。
	snapshot, err := r.Store.Cookies.GetSelectionBrowserSessionOwned(ctx, id, owner)
	if err != nil {
		return nil, err
	}
	return selectionReadSession{cookies: r.Store.Cookies, snapshot: snapshot}, nil
}

// selectionReadSession 在适配器内持有并发快照，仅供同一读取请求同步使用。
type selectionReadSession struct {
	// cookies 承担状态加密及原子写回。
	cookies *db.Cookies
	// snapshot 固定初始账号归属和凭证密文，避免旧任务覆盖新登录。
	snapshot *db.SelectionBrowserSession
}

// CookieHeader 只向内部浏览器管道提供初始化 Cookie。
func (s selectionReadSession) CookieHeader() string { return s.snapshot.Cookie }

// StorageState 返回可恢复的选品浏览器存储。
func (s selectionReadSession) StorageState() json.RawMessage { return s.snapshot.State }

// Save 以原始密文快照进行乐观并发检查并加密保存。
func (s selectionReadSession) Save(ctx context.Context, state json.RawMessage) (bool, error) {
	return s.cookies.SaveSelectionBrowserSession(ctx, s.snapshot, state)
}
