package server

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/db"
)

// TestPlatformNicknameSeparate 验证列表和单账号详情各自保留备注和真实平台昵称。
func TestPlatformNicknameSeparate(t *testing.T) {
	// srv、store、cleanup 是隔离的测试服务及数据库。
	srv, store, cleanup := newTestServer(t)
	defer cleanup()
	// handler 与 cookie 提供已认证的真实账号路由。
	handler := srv.Router()
	cookie := loginHelper(t, handler)
	// ctx 用于测试资料修改。
	ctx := context.Background()
	// remark 是用户编辑的本地显示名称。
	remark := "工作号"
	if _, err := store.Cookies.UpdateSettings(ctx, "acc1", db.AccountSettingsUpdate{UserID: 1, Remark: &remark}); err != nil {
		t.Fatal(err)
	}
	for _, nick := range []string{"", "海风与山"} {
		if err := store.Cookies.UpdateProfile(ctx, "acc1", nick, ""); err != nil {
			t.Fatal(err)
		}
		for _, path := range []string{"/api/v1/accounts/details", "/api/v1/accounts/acc1"} {
			// req 只读取测试用户的账号详情。
			req := httptest.NewRequest(http.MethodGet, path, nil)
			req.AddCookie(cookie)
			// rec 记录列表或单账号 JSON。
			rec := httptest.NewRecorder()
			handler.ServeHTTP(rec, req)
			if rec.Code != 200 {
				t.Fatalf("path=%s status=%d", path, rec.Code)
			}
			var row map[string]any
			if path == "/api/v1/accounts/details" {
				var rows []map[string]any
				if err := json.Unmarshal(rec.Body.Bytes(), &rows); err != nil || len(rows) != 1 {
					t.Fatal("列表返回错误")
				}
				row = rows[0]
			} else if err := json.Unmarshal(rec.Body.Bytes(), &row); err != nil {
				t.Fatal(err)
			}
			if row["platform_nickname"] != nick || row["nickname"] != remark || row["remark"] != remark {
				t.Fatalf("字段错位 path=%s nickname=%v platform_nickname=%v", path, row["nickname"], row["platform_nickname"])
			}
		}
	}
}

// TestCategoryExpiredPrompt 验证续期失败时给出重新授权入口并保持当前管理会话。
func TestCategoryExpiredPrompt(t *testing.T) {
	// srv、cleanup 用于隔离测试服务。
	srv, _, cleanup := newTestServer(t)
	defer cleanup()
	srv.applications.itemCategoryRecommendation = &itemCategoryHandlerCoveragePort{err: itemapp.ErrCategorySessionExpired}
	// handler 是真实管理路由。
	handler := srv.Router()
	// rec 保存当前账号的类目查询响应。
	rec := serveChatCoverageRequest(handler, loginHelper(t, handler), http.MethodPost, "/api/v1/items/publish-categories/recommend", "{\"cookie_id\":\"acc1\",\"keyword\":\"软件\"}")
	var body map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil || rec.Code != http.StatusConflict || body["code"] != "platform_session_expired" || body["message"] != itemapp.ErrCategorySessionExpired.Error() {
		t.Fatalf("未提示重新授权 status=%d body=%s", rec.Code, rec.Body)
	}
}
