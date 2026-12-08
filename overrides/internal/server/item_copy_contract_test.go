package server

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/db"
)

// itemCopySourceStub 提供线上商品的固定快照。
type itemCopySourceStub struct {
	itemStockPortStub
	// calls 统计线上读取次数，用于验证预检可恢复。
	calls  int
	absent string
}

// SellerItemState 模拟两个完整卖家目录共同确认的目标状态。
func (p *itemCopySourceStub) SellerItemState(ctx context.Context, userID int64, account, item string) (string, error) {
	if item == p.absent {
		return "absent", nil
	}
	return "active", nil
}

// GetCopySource 返回用于隔离测试的商品资料。
func (port *itemCopySourceStub) GetCopySource(ctx context.Context, userID int64, account, item string) (itemapp.CopySource, error) {
	port.calls++
	if account == "copy-target" {
		return itemapp.CopySource{Title: "改过的标题", Quantity: 7, PriceCents: 120, Images: []string{"https://images.example.org/target.jpg"}}, nil
	}
	return itemapp.CopySource{Title: "测试虚拟商品", Description: "测试正文", PriceCents: 120,
		Images: []string{"https://images.example.org/p.jpg"}, Quantity: 10000}, nil
}

// TestItemCopyContract 验证真实路由对账号和规则的预检及批次去重。
func TestItemCopyContract(t *testing.T) {
	// srv、store 和 cleanup 是隔离的 SQLite 测试实例和其清理函数。
	srv, store, cleanup := newTestServer(t)
	defer cleanup()
	// ctx 用于准备数据库夹具。
	ctx := context.Background()
	// user、err 是管理账号和读取结果。
	user, err := store.Users.GetByUsername(ctx, "admin")
	if err != nil {
		t.Fatal(err)
	}
	if err := store.Cookies.Save(ctx, "copy-target", "test-cookie", user.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := store.DB.ExecContext(ctx, `INSERT INTO item_info (cookie_id,item_id,item_title) VALUES ('acc1','copy-source','目录标题')`); err != nil {
		t.Fatal(err)
	}
	if _, err := store.Automation.Create(ctx, db.AutomationRuleInput{
		UserID: user.ID, CookieID: "acc1", ItemID: "copy-source", Name: "付款发链接", TriggerType: "order_paid",
		Enabled: true, Priority: 97, ConfigJSON: "{}",
		Actions: []db.AutomationActionInput{{ActionType: "send_text", MessageTemplate: "测试链接", Enabled: true, SortOrder: 1}},
	}); err != nil {
		t.Fatal(err)
	}
	// port 替换原线上读取端口，发布预检和规则仍使用真实 SQLite。
	port := &itemCopySourceStub{}
	srv.applications.itemStock = port
	// handler、session 是完整路由和管理员登录会话。
	handler := srv.Router()
	session := loginHelper(t, handler)
	// preview 发起同步预检。
	preview := func(body string) itemCopyPreviewResponse {
		// request、response 保存单次预检交换。
		request := httptest.NewRequest(http.MethodPost, "/api/v1/items/acc1/copy-source/copy-preview", strings.NewReader(body))
		request.Header.Set("Content-Type", "application/json")
		request.AddCookie(session)
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, request)
		assertOpenAPISuccessResponse(t, request, response)
		// result 保存解析后的批次及规则摘要。
		var result itemCopyPreviewResponse
		if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil {
			t.Fatal(err)
		}
		return result
	}
	// first、second 是首次预检及同一账号组合重新打开时的结果。
	first := preview(`{"target_cookie_id":"copy-target"}`)
	second := preview(`{"target_cookie_id":"copy-target"}`)
	if first.Batch.ID != second.Batch.ID || port.calls != 1 || first.RuleName != "付款发链接" || !first.RuleEnabled ||
		len(first.Batch.Rows) != 1 || first.Batch.Rows[0].CookieID != "copy-target" ||
		first.Batch.Rows[0].Title != "测试虚拟商品" || first.Batch.Rows[0].Quantity != 1 {
		t.Fatalf("同步预检未保留来源或重复读取: %+v %+v", first, second)
	}
	// details 是真实持久化的批次明细。
	details, err := srv.itemBatchManagementApplication().GetBatch(ctx, user.ID, first.Batch.ID)
	if err != nil {
		t.Fatal(err)
	}
	// config 保存从数据库回读的规则快照。
	var config itemapp.BatchPreviewAutomation
	if err := json.Unmarshal([]byte(details.Rows[0].AutomationJSON), &config); err != nil {
		t.Fatal(err)
	}
	if config.CopyPaidRule == nil || config.CopyPaidRule.Priority != 97 || len(config.CopyPaidRule.Actions) != 1 ||
		config.CopyPaidRule.Actions[0].MessageTemplate != "测试链接" {
		t.Fatalf("发布任务缺少发货规则配置: %+v", config.CopyPaidRule)
	}

	// legacyMessage 是发布失败曾用的包装，内部包含闲鱼明确的多库存拒绝。
	legacyMessage := "远端发布调用失败且结果未知: FAIL_BIZ_ITEM_ERROR_MULTI_INVENTORY_ITEM_CAN_NOT_PUBLISH::亲，您不能发布多库存宝贝哦"
	if _, err := store.DB.ExecContext(ctx, "UPDATE item_publish_batches SET status='failed',failed_count=1 WHERE id=?", first.Batch.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := store.DB.ExecContext(ctx, "UPDATE item_publish_batch_rows SET status='failed', quantity=10000, failure_kind='uncertain_remote',error_message=? WHERE batch_id=?", legacyMessage, first.Batch.ID); err != nil {
		t.Fatal(err)
	}
	// failed 是兼容展示中的明确拒绝结果，用户可以选择一件库存重新预览。
	failed := preview(`{"target_cookie_id":"copy-target"}`)
	if failed.Batch.Status != "failed" || failed.Batch.Rows[0].FailureKind != "stock_permission_missing" {
		t.Fatalf("旧版库存拒绝未转换: %+v", failed)
	}
	// reset 应保留批次和规则快照，仅恢复确认前的状态。
	reset := preview(`{"target_cookie_id":"copy-target","retry_single_stock":true}`)
	if reset.Batch.Status != "preview" || reset.Batch.Rows[0].Quantity != 1 || reset.Batch.Rows[0].Status != "pending" ||
		reset.Batch.ID != first.Batch.ID || reset.RuleName != first.RuleName || port.calls != 1 {
		t.Fatalf("旧版库存拒绝未恢复为一件预检: %+v", reset)
	}

	// 此商品发布后即使目标改名，也能按批次关联返回同一个商品。
	if _, err := store.DB.ExecContext(ctx, "UPDATE item_publish_batches SET status='completed',success_count=1 WHERE id=?", first.Batch.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := store.DB.ExecContext(ctx, "UPDATE item_publish_batch_rows SET status='success',item_id='12345' WHERE batch_id=?", first.Batch.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := store.DB.ExecContext(ctx, "INSERT INTO item_info (cookie_id,item_id,item_title) VALUES ('copy-target','12345','改过的标题')"); err != nil {
		t.Fatal(err)
	}
	// 清除新增的来源字段以模拟升级前的记录，反向同步必须通过原批次哈希找到源 ID。
	if _, err := store.DB.ExecContext(ctx, "UPDATE item_publish_batch_rows SET automation_json=? WHERE batch_id=?", strings.ReplaceAll(details.Rows[0].AutomationJSON, `"copy_source_account":"acc1"`, `"copy_source_account":""`), first.Batch.ID); err != nil {
		t.Fatal(err)
	}
	update := preview(`{"target_cookie_id":"copy-target"}`)
	again := preview(`{"target_cookie_id":"copy-target"}`)
	if update.TargetItemID != "12345" || update.PreviousTitle != "改过的标题" || update.Batch.Rows[0].Title != "测试虚拟商品" ||
		update.Batch.Rows[0].Quantity != 7 || !itemapp.IsLinkedCopyUpdate(update.Batch.ID) || again.Batch.ID != update.Batch.ID {
		t.Fatalf("正向应更新同一目标并复用预检: %+v", update)
	}
	// 模拟旧版本留下的反向副本，反向预检必须优先回到原始商品。
	reverseID := itemapp.CopyBatchID(user.ID, "copy-target", "12345", "acc1")
	if _, err := store.DB.ExecContext(ctx, `INSERT INTO item_publish_batches(id,user_id,default_cookie_id,filename,status) VALUES (?,?,?,'跨账号同步','completed')`, reverseID, user.ID, "acc1"); err != nil {
		t.Fatal(err)
	}
	if _, err := store.DB.ExecContext(ctx, `INSERT INTO item_publish_batch_rows(batch_id,row_no,cookie_id,item_id,title,status) VALUES (?,1,'acc1','old-duplicate','旧副本','success')`, reverseID); err != nil {
		t.Fatal(err)
	}
	if _, err := store.Automation.Create(ctx, db.AutomationRuleInput{UserID: user.ID, CookieID: "copy-target", ItemID: "12345", Name: "目标付款规则", TriggerType: "order_paid", Enabled: true, ConfigJSON: "{}", Actions: []db.AutomationActionInput{{ActionType: "send_text", MessageTemplate: "链接", Enabled: true, SortOrder: 1}}}); err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequest(http.MethodPost, "/api/v1/items/copy-target/12345/copy-preview", strings.NewReader(`{"target_cookie_id":"acc1"}`))
	req.Header.Set("Content-Type", "application/json")
	req.AddCookie(session)
	res := httptest.NewRecorder()
	handler.ServeHTTP(res, req)
	assertOpenAPISuccessResponse(t, req, res)
	var reverse itemCopyPreviewResponse
	if err := json.Unmarshal(res.Body.Bytes(), &reverse); err != nil {
		t.Fatal(err)
	}
	if reverse.TargetItemID != "copy-source" || !itemapp.IsLinkedCopyUpdate(reverse.Batch.ID) {
		t.Fatalf("反向应编辑原商品: %+v", reverse)
	}

	// 已关联商品消失后不再回显旧失败任务，并且并发预检复用同一新建批次。
	port.absent = "12345"
	replacement := preview(`{"target_cookie_id":"copy-target"}`)
	repeated := preview(`{"target_cookie_id":"copy-target"}`)
	if replacement.TargetItemID != "" || replacement.ReplacesItemID != "12345" || replacement.Batch.ID == first.Batch.ID || replacement.Batch.ID != repeated.Batch.ID {
		t.Fatalf("失效关联未生成独立可恢复的新建预览: %+v", replacement)
	}
}
