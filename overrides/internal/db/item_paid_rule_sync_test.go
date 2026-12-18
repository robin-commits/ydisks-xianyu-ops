package db

import (
	"context"
	"reflect"
	"testing"
)

// TestMultiDB_PaidRuleSurvivesListingGap 用真实模板和发货动作复现售罄与上架之间的在售列表空窗。
func TestMultiDB_PaidRuleSurvivesListingGap(t *testing.T) {
	// target 是当前可用的隔离测试库。
	for _, target := range allTestTargets(t) {
		t.Run(target.name, func(t *testing.T) {
			defer target.cleanup()
			checkPaidRuleSync(t, target.store)
		})
	}
}

// checkPaidRuleSync 同时验证在售目录、跨账号隔离、禁用状态和明确删除。
func checkPaidRuleSync(t *testing.T, store *Store) {
	t.Helper()
	// ctx 仅用于当前模拟同步。
	ctx := context.Background()
	// user、account 共同限定商品及发货规则的归属。
	user, account := seedAccount(t, store)
	// template、err 是商品付款后发送的模板和创建结果。
	template, err := store.DeliveryTemplates.Create(ctx, DeliveryTemplateInput{UserID: user, Name: "测试模板", Enabled: true, Messages: []string{"测试正文"}})
	if err != nil {
		t.Fatal(err)
	}
	// create 在同一商品上分别构造启用和禁用的规则，保留模板绑定及动作顺序。
	create := func(item string, enabled bool) *AutomationRule {
		t.Helper()
		// row 保存本地商品配置。
		row := ItemInfoRow{CookieID: account, ItemID: item, ItemTitle: "测试商品", MultiQuantityDelivery: true}
		// 先将商品记为当前在售。
		if err := store.Items.Upsert(ctx, &row); err != nil {
			t.Fatal(err)
		}
		// id、createErr 保存付款规则的标识与写入错误。
		id, createErr := store.Automation.Create(ctx, AutomationRuleInput{
			CookieID: account, UserID: user, ItemID: item, Name: "测试发货", TriggerType: "order_paid", Enabled: enabled, Priority: 10, ConfigJSON: "{}",
			Actions: []AutomationActionInput{
				{ActionType: "send_template", Enabled: true, DeliveryTemplateID: template, SortOrder: 1},
				{ActionType: "confirm_shipment", Enabled: true, SortOrder: 2},
			},
		})
		if createErr != nil {
			t.Fatal(createErr)
		}
		// rule、readErr 记录同步前数据库返回的完整规则。
		rule, readErr := store.Automation.Get(ctx, id)
		if readErr != nil || rule == nil || len(rule.Actions) != 2 {
			t.Fatalf("读取规则失败 %v", readErr)
		}
		return rule
	}
	// live 保存本次缺失与重上架使用的启用规则。
	live := create("sold", true)
	// disabled 必须在重上架后仍然停用。
	disabled := create("paused", false)
	// removed 覆盖在售时主动删除。
	removed := create("delete-now", true)
	// 验证主动删除会解除绑定。
	if err := store.Items.Delete(ctx, account, removed.ItemID); err != nil {
		t.Fatal(err)
	}
	assertCleanupCount(t, store, 0, "SELECT COUNT(*) FROM automation_rules WHERE id=?", removed.ID)
	assertCleanupCount(t, store, 1, "SELECT COUNT(*) FROM item_info WHERE cookie_id=? AND item_id=? AND deleted_at IS NOT NULL", account, removed.ItemID)
	// other 验证两个账号的同名商品不会互相影响。
	const other = "other-account"
	// 两账号同属一个用户。
	if err := store.Cookies.Save(ctx, other, "unb=test", user); err != nil {
		t.Fatal(err)
	}
	// 在第二个账号创建同 ID 商品。
	if err := store.Items.UpsertBasic(ctx, &ItemInfoRow{CookieID: other, ItemID: live.ItemID}); err != nil {
		t.Fatal(err)
	}
	// syncFull 仅调用数据库同步，测试不执行任何消息或发货动作。
	syncFull := func(rows ...ItemInfoRow) {
		t.Helper()
		// 传入空切片表示远端明确返回空列表。
		if _, err := store.Items.SyncFromRemote(ctx, account, rows); err != nil {
			t.Fatal(err)
		}
	}
	// assertRule 确认同一条规则及其动作没有被重建、替换或意外启用。
	assertRule := func(want *AutomationRule) {
		t.Helper()
		// got、readErr 获取当前持久化后的规则。
		got, readErr := store.Automation.Get(ctx, want.ID)
		if readErr != nil || got == nil || got.Enabled != want.Enabled || got.CookieID != account || got.ItemID != want.ItemID || !reflect.DeepEqual(got.Actions, want.Actions) {
			t.Fatalf("规则 %d 或动作被修改 %v", want.ID, readErr)
		}
	}
	syncFull(ItemInfoRow{ItemID: "other"})
	assertRule(live)
	syncFull()
	syncFull()
	assertRule(live)
	assertRule(disabled)
	assertCleanupCount(t, store, 2, "SELECT COUNT(*) FROM item_info WHERE cookie_id=? AND deleted_at IS NULL AND platform_off_shelf=1", account)
	assertCleanupCount(t, store, 1, "SELECT COUNT(*) FROM item_info WHERE cookie_id=? AND item_id=? AND deleted_at IS NULL AND platform_off_shelf=0", other, live.ItemID)
	// visible、listErr 用管理列表确认下架记录不冒充在售商品。
	visible, listErr := store.Items.AllForCookie(ctx, account)
	if listErr != nil || len(visible) != 0 {
		t.Fatalf("下架仍然可见 %v", listErr)
	}
	// 验证主动上架路径，不依赖后续同步来找回规则。
	if err := store.Items.RestoreRelistedItem(ctx, ItemInfoRow{CookieID: account, ItemID: live.ItemID, ItemTitle: "重上架"}); err != nil {
		t.Fatal(err)
	}
	assertRule(live)
	syncFull(ItemInfoRow{ItemID: live.ItemID}, ItemInfoRow{ItemID: disabled.ItemID}, ItemInfoRow{ItemID: "unrelated"})
	assertRule(live)
	assertRule(disabled)
	assertCleanupCount(t, store, 2, "SELECT COUNT(*) FROM item_info WHERE cookie_id=? AND platform_off_shelf=0 AND deleted_at IS NULL AND multi_quantity_delivery=1", account)
	// matches、matchErr 保证上架后只匹配原规则，不会把旧规则发到新商品。
	matches, matchErr := store.Automation.Match(ctx, account, live.ItemID, "order_paid")
	if matchErr != nil || len(matches) != 1 || matches[0].ID != live.ID {
		t.Fatalf("重新上架未匹配原规则 %v", matchErr)
	}
	// item 分别是已停用规则的商品和从未设置规则的商品。
	for _, item := range []string{disabled.ItemID, "unrelated"} {
		// rules、err 来自匹配查询，预期结果为空。
		if rules, err := store.Automation.Match(ctx, account, item, "order_paid"); err != nil || len(rules) != 0 {
			t.Fatalf("商品 %s 不应匹配 %v", item, err)
		}
	}
	syncFull()
	// 验证已下架的商品也能被明确清理。
	if err := store.Items.Delete(ctx, account, live.ItemID); err != nil {
		t.Fatal(err)
	}
	syncFull(ItemInfoRow{ItemID: live.ItemID})
	assertCleanupCount(t, store, 0, "SELECT COUNT(*) FROM automation_rules WHERE id=?", live.ID)
	assertRule(disabled)
	assertCleanupCount(t, store, 0, "SELECT COUNT(*) FROM automation_runs WHERE cookie_id=?", account)
}
