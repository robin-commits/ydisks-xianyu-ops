package adapter

import (
	"context"
	"os"
	"testing"
	"time"

	"xianyu-go/internal/xianyu/mtop"
	"xianyu-go/internal/xianyu/mtop/mtopsim"
)

// saleSnapshot 让模拟器在下架期间返回指定的编辑状态，成功上架后的回读沿用真实结果。
type saleSnapshot struct {
	*saleCatalog
	// code 仅替换模拟器默认的下架状态。
	code string
}

// FetchItemEditDetail 保留完整商品快照及库存，只调整卖家接口的下架状态码。
func (c *saleSnapshot) FetchItemEditDetail(ctx context.Context, value, id string) (*mtop.ItemEditDetail, error) {
	// d、err 是真实解析器读到的编辑快照和调用结果。
	d, err := c.ClientImpl.FetchItemEditDetail(ctx, value, id)
	if err == nil && d != nil && d.Status == "-2" {
		d.Status = c.code
	}
	return d, err
}

// TestSoldCloudFlow 复现首轮冲突后第二轮或第三轮出现明确售罄，验证调度、同编号单次编辑和终止保护。
func TestSoldCloudFlow(t *testing.T) {
	// tc 指定每轮编辑快照、下架目录和期望终态。
	for _, tc := range []struct {
		name               string
		snapshots, reasons []string
		want               string
	}{
		{"首轮已售", []string{"1"}, []string{"售出下架", "售出下架"}, "restored"},
		{"第二轮已售", []string{"7", "1"}, []string{"售出下架", "售出下架", "售出下架"}, "restored"},
		{"第三轮已售", []string{"0", "7", "1"}, []string{"售出下架", "售出下架", "售出下架", "售出下架"}, "restored"},
		{"持续冲突", []string{"7", "7", "7"}, []string{"售出下架", "售出下架", "售出下架"}, "status_conflict"},
		{"中途人工", []string{"7", "1"}, []string{"售出下架", "主动下架"}, "not_sold"},
		{"二次核对平台下架", []string{"1"}, []string{"售出下架", "店小二下架"}, "not_sold"},
		{"原因缺失", []string{"1"}, []string{""}, "not_sold"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			// ctx 是测试专用的本地上下文。
			ctx := context.Background()
			// store、cleanup 对应完整迁移后的临时库与回收函数。
			store, cleanup := newAdapterTestStore(t)
			defer cleanup()
			// g 模拟卖家、订单和商品，不访问外部网络。
			g := mtopsim.New()
			// seller 用于绑定同一测试账号。
			const seller = "2200000000001"
			// value 是该卖家的模拟凭证。
			value := g.AddAccount(seller, "测试卖家")
			// id 是应恢复的唯一商品。
			id := g.AddItemWithStock(seller, "测试商品", "1.00", 1)
			g.SellOut(id)
			// ddl、err 验证云端实际策略表和触发器。
			ddl, err := os.ReadFile("../../packaging/sold-relist/install.sql")
			if err != nil {
				t.Fatal(err)
			}
			if err = store.Cookies.UpdateValueExisting(ctx, "cid", value); err != nil {
				t.Fatal(err)
			}
			// exec 仅向独立的夹具数据库写入测试数据。
			exec := func(sql string, args ...any) {
				t.Helper()
				if _, err = store.DB.Exec(sql, args...); err != nil {
					t.Fatal(err)
				}
			}
			exec("UPDATE cookies SET auto_relist=1 WHERE id='cid'")
			exec("INSERT OR IGNORE INTO cookie_status(cookie_id,enabled) VALUES('cid',1)")
			exec(string(ddl))
			exec("UPDATE ydisks_sale_policy SET since=unixepoch()-7200")
			exec("INSERT INTO item_info(cookie_id,item_id,platform_off_shelf) VALUES('cid',?,1)", id)
			// paid 模拟首轮已经到期。
			paid := time.Now().Unix() - 35
			exec("INSERT INTO orders(cookie_id,item_id,order_id,order_status,paid_at) VALUES('cid',?,'paid','shipped',?)", id, time.Unix(paid, 0).UTC().Format(time.RFC3339))
			// client 的所有编辑和回读都在内存网关中完成。
			client := &saleSnapshot{saleCatalog: &saleCatalog{g.Client(), id, tc.reasons}}
			// port 走生产轮询入口，包括事务领取和落库。
			port := NewItemPublishPort(store, func() mtop.Client { return client }, nil, nil, nil)
			// run 每次检查领取状态。
			run := func(want bool) {
				t.Helper()
				// found、runErr 表示是否触发工作和复查错误。
				found, runErr := port.RunSoldCheck(ctx)
				if runErr != nil || found != want {
					t.Fatalf("领取 %v 预期 %v 错误 %v", found, want, runErr)
				}
			}
			// index、code 是当前阶段和该轮可见状态。
			for index, code := range tc.snapshots {
				client.code = code
				if index > 0 {
					exec("UPDATE ydisks_sale_review SET due=unixepoch() WHERE result='pending'")
				}
				run(true)
				// result、step、due 用于核实状态迁移、次数和计划时间。
				var result string
				// step 是已完成的检查次数。
				var step int
				// due 始终相对于原付款时间。
				var due int64
				if err = store.DB.QueryRow("SELECT result,step,due FROM ydisks_sale_review WHERE sale='paid'").Scan(&result, &step, &due); err != nil {
					t.Fatal(err)
				}
				if step != index+1 {
					t.Fatalf("阶段 %d 错误", step)
				}
				if index+1 < len(tc.snapshots) {
					if result != "pending" || due != paid+[]int64{120, 300}[index] || g.CallCount(mtopsim.APIItemEdit) != 0 {
						t.Fatalf("未按计划复查 %s %d", result, due-paid)
					}
				} else if result != tc.want || due != 0 {
					t.Fatalf("阶段 %d 实际 %s 预期 %s", step, result, tc.want)
				}
				run(false)
			}
			// expected 限定旧单重读和目录冲突均不得导致重复编辑。
			expected := 0
			if tc.want == "restored" {
				expected = 1
			}
			// row、ok 验证原编号和恢复后的库存。
			row, ok := g.Item(id)
			if !ok || row.OnSale != (expected == 1) || row.Quantity != expected || g.CallCount(mtopsim.APIItemEdit) != expected {
				t.Fatalf("提交次数或回读错误 %v", g.CallSequence())
			}
		})
	}
}
