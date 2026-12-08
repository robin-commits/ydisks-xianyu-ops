package server

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/db"
)

// itemPlatformDeleteStub 模拟平台给出的删除状态。
type itemPlatformDeleteStub struct {
	itemPlatformLifecyclePortStub
	// deleted 是闲鱼是否确认删除。
	deleted bool
	// error 是平台应用返回的错误。
	error error
}

// DeleteOffShelf 返回模拟的删除结果。
func (port *itemPlatformDeleteStub) DeleteOffShelf(context.Context, int64, string, string) (bool, error) {
	return port.deleted, port.error
}

// TestItemPlatformDeleteContract 验证平台明确确认后才清理本地记录。
func TestItemPlatformDeleteContract(t *testing.T) {
	// srv、store、cleanup 是独立的测试实例及其 SQLite 数据库。
	srv, store, cleanup := newTestServer(t)
	defer cleanup()
	// ctx 是准备测试商品和检查结果使用的上下文。
	ctx := context.Background()
	if _, err := store.DB.ExecContext(ctx, `INSERT INTO item_info (cookie_id,item_id,item_title) VALUES ('acc1','12345','测试商品')`); err != nil {
		t.Fatal(err)
	}
	// port 先拒绝在售删除，然后模拟平台确认下架商品已删除。
	port := &itemPlatformDeleteStub{error: itemapp.ErrDeleteRequiresOffShelf}
	srv.applications.itemPlatformLifecycle = port
	// handler、session 是真实路由与管理员凭证。
	handler := srv.Router()
	session := loginHelper(t, handler)
	// request、response 保存当前删除请求及响应。
	request := httptest.NewRequest(http.MethodDelete, "/api/v1/items/acc1/12345/platform", nil)
	request.AddCookie(session)
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	if response.Code != http.StatusConflict {
		t.Fatalf("在售拒绝状态错误: %d", response.Code)
	}
	if _, err := store.Items.Get(ctx, "acc1", "12345"); err != nil {
		t.Fatal(err)
	}
	port.deleted = true
	port.error = nil
	response = httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	assertOpenAPISuccessResponse(t, request, response)
	if _, err := store.Items.Get(ctx, "acc1", "12345"); !errors.Is(err, db.ErrNotFound) {
		t.Fatalf("成功后商品目录未清理: %v", err)
	}
}

// ListOffShelf 返回指定测试账号第二页的下架商品。
func (port *itemPlatformDeleteStub) ListOffShelf(ctx context.Context, userID int64, account string, page int) (itemapp.OffShelfPage, error) {
	if account != "acc1" || page != 2 {
		return itemapp.OffShelfPage{}, errors.New("unexpected account or page")
	}
	return itemapp.OffShelfPage{Items: []itemapp.OffShelfItem{{ID: "12345", Title: "测试商品"}}, HasMore: true}, nil
}

// TestItemOffShelfListContract 通过真实路由核对分页和响应字段。
func TestItemOffShelfListContract(t *testing.T) {
	srv, _, cleanup := newTestServer(t)
	defer cleanup()
	srv.applications.itemPlatformLifecycle = &itemPlatformDeleteStub{}
	handler := srv.Router()
	request := httptest.NewRequest(http.MethodGet, "/api/v1/items/cookie/acc1/off-shelf?page=2", nil)
	request.AddCookie(loginHelper(t, handler))
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	assertOpenAPISuccessResponse(t, request, response)
}

// RelistOffShelf 在模拟卖家端记录指定商品的上架调用。
func (p *itemPlatformDeleteStub) RelistOffShelf(ctx context.Context, userID int64, account, item string) error {
	if account != "acc1" || item != "12345" {
		return errors.New("wrong relist target")
	}
	return p.error
}

// TestItemRelistContract 验证真实路由将当前用户选择的上下架操作及失败原因传给页面。
func TestItemRelistContract(t *testing.T) {
	s, _, close := newTestServer(t)
	defer close()
	p := &itemPlatformDeleteStub{}
	s.applications.itemPlatformLifecycle = p
	h := s.Router()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/items/acc1/12345/relist", nil)
	req.AddCookie(loginHelper(t, h))
	res := httptest.NewRecorder()
	h.ServeHTTP(res, req)
	assertOpenAPISuccessResponse(t, req, res)
	p.error = itemapp.ErrRelistEditUnsupported
	res = httptest.NewRecorder()
	h.ServeHTTP(res, req)
	if res.Code != http.StatusConflict {
		t.Fatalf("relist refusal: %s", res.Body.String())
	}
}

// TestOffShelfCatalogSurvivesRefresh 验证下架后的列表刷新保留规则，上架后同一商品恢复可见。
func TestOffShelfCatalogSurvivesRefresh(t *testing.T) {
	_, store, cleanup := newTestServer(t)
	defer cleanup()
	ctx := context.Background()
	user, err := store.Users.GetByUsername(ctx, "admin")
	if err != nil {
		t.Fatal(err)
	}
	row := db.ItemInfoRow{CookieID: "acc1", ItemID: "shelf-test", ItemTitle: "测试"}
	if err = store.Items.UpsertBasic(ctx, &row); err != nil {
		t.Fatal(err)
	}
	if _, err = store.Automation.Create(ctx, db.AutomationRuleInput{UserID: user.ID, CookieID: "acc1", ItemID: row.ItemID, Name: "付款规则", TriggerType: "order_paid", Enabled: true, ConfigJSON: "{}", Actions: []db.AutomationActionInput{{ActionType: "send_text", MessageTemplate: "链接", Enabled: true, SortOrder: 1}}}); err != nil {
		t.Fatal(err)
	}
	if err = store.Items.SetPlatformOffShelf(ctx, "acc1", row.ItemID, true); err != nil {
		t.Fatal(err)
	}
	if _, err = store.Items.SyncFromRemote(ctx, "acc1", nil); err != nil {
		t.Fatal(err)
	}
	listed, err := store.Items.AllForCookie(ctx, "acc1")
	if err != nil {
		t.Fatal(err)
	}
	for _, x := range listed {
		if x.ItemID == row.ItemID {
			t.Fatal("下架仍在商品列表")
		}
	}
	var rules int
	if err = store.DB.QueryRowContext(ctx, "SELECT count(*) FROM automation_rules WHERE cookie_id='acc1' AND item_id=? AND deleted_at IS NULL AND enabled=1", row.ItemID).Scan(&rules); err != nil || rules != 1 {
		t.Fatalf("规则丢失: %d %v", rules, err)
	}
	if _, err = store.Items.SavePageFromRemote(ctx, "acc1", []db.ItemInfoRow{row}); err != nil {
		t.Fatal(err)
	}
	listed, err = store.Items.AllForCookie(ctx, "acc1")
	if err != nil {
		t.Fatal(err)
	}
	for _, x := range listed {
		if x.ItemID == row.ItemID {
			return
		}
	}
	t.Fatal("重新上架后未恢复商品")
}
