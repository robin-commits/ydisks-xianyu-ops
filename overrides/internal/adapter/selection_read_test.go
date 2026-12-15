package adapter

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"testing"
	"xianyu-go/internal/application/selectionread"
	"xianyu-go/internal/db"
)

// TestExecuteBrowserStateBoundary 验证状态仅经内部管道传递，并按读取结果控制加密保存。
func TestExecuteBrowserStateBoundary(t *testing.T) {
	t.Setenv("XIANYU_DATA_KEY", "selection-app-test-key")
	// ctx 是同步测试上下文。
	ctx := context.Background()
	// conn 和 dialect 使用独立临时 SQLite 数据库。
	conn, dialect, err := db.Open(ctx, filepath.Join(t.TempDir(), "db.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	// store 提供生产路径相同的账号与设置仓储。
	store := db.NewStore(conn, dialect)
	// owner 是合成用户标识。
	var owner int64
	// err 检查合成测试用户是否成功建立。
	if err := conn.QueryRow(`INSERT INTO users(username,email,password_hash) VALUES('reader','reader@example.test','test') RETURNING id`).Scan(&owner); err != nil {
		t.Fatal(err)
	}
	// err 检查初始账号凭证是否已加密保存。
	if err := store.Cookies.Save(ctx, "first", "token=fixture", owner); err != nil {
		t.Fatal(err)
	}
	// state 是用于核对内部边界的合成浏览器状态。
	state := json.RawMessage(`{"cookies":[{"domain":".goofish.com","name":"token","value":"internal-only"}],"origins":[]}`)
	// run 模拟成功读取，并确认账号凭证只出现在内部输入中。
	run := func(ctx context.Context, input []byte) ([]byte, error) {
		// request 是送给浏览器子进程的合成请求。
		var request map[string]any
		// err 检查内部输入是否保持有效 JSON。
		if err := json.Unmarshal(input, &request); err != nil {
			t.Fatal(err)
		}
		if request["account"] != "first" || request["cookie"] != "token=fixture" {
			t.Fatal("incorrect browser credentials")
		}
		return json.Marshal(map[string]any{"account": "first", "payload": map[string]any{"item_id": "100001"}, "_storage_state": state})
	}
	// output 是传回父服务的公开业务结果。
	output, err := selectionread.Execute(ctx, SelectionReadRepository{Store: store}, map[string]any{"mode": "item"}, "1", run)
	if err != nil || strings.Contains(string(output), "internal-only") || strings.Contains(string(output), "_storage_state") || !strings.Contains(string(output), `"session_saved":true`) {
		t.Fatal("private state boundary failed")
	}
	// restored 验证成功读取后可以恢复状态。
	restored, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "first", owner)
	if err != nil || len(restored.State) == 0 {
		t.Fatal("successful state was not saved")
	}
	// failedRun 返回含部分结果的平台停止响应，不得替换已有状态。
	failedRun := func(ctx context.Context, input []byte) ([]byte, error) {
		return json.Marshal(map[string]any{"payload": map[string]any{"rows": []any{}, "stopped": "VERIFY_REQUIRED"}, "_storage_state": json.RawMessage(`{"cookies":[],"origins":[]}`)})
	}
	// err 检查受限批次仍返回清理后的业务结果。
	if _, err := selectionread.Execute(ctx, SelectionReadRepository{Store: store}, map[string]any{}, "1", failedRun); err != nil {
		t.Fatal(err)
	}
	// after 保存原正常状态，用于核对中断任务没有写回。
	after, err := store.Cookies.GetSelectionBrowserSessionOwned(ctx, "first", owner)
	if err != nil || string(after.State) != string(restored.State) {
		t.Fatal("stopped reader replaced state")
	}
	// processFailure 验证子进程失败即使携带状态也不得保存。
	processFailure := func(ctx context.Context, input []byte) ([]byte, error) {
		return []byte(`{"error":"reader","_storage_state":{"cookies":[],"origins":[]}}`), errors.New("fixture exit")
	}
	// err 检查失败进程的固定错误码可以安全传递。
	if _, err := selectionread.Execute(ctx, SelectionReadRepository{Store: store}, map[string]any{}, "1", processFailure); err != nil {
		t.Fatal(err)
	}
	// err 检查账号排序冲突会中止读取。
	if _, err := selectionread.Execute(ctx, SelectionReadRepository{Store: store}, map[string]any{"expected_account": "other"}, "1", run); err == nil {
		t.Fatal("account mismatch accepted")
	}
	// err 检查非法用户标识会被拒绝。
	if _, err := selectionread.Execute(ctx, SelectionReadRepository{Store: store}, map[string]any{}, "invalid", run); err == nil {
		t.Fatal("invalid owner accepted")
	}
}
