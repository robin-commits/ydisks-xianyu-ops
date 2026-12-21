package adapter

import (
	"context"
	"testing"

	"xianyu-go/internal/xianyu/mtop"
	"xianyu-go/internal/xianyu/mtop/mtopsim"
)

// saleCatalog 只模拟卖家目录的原因。详情、提交、回读均走真实客户端和内存网关。
type saleCatalog struct {
	*mtop.ClientImpl
	// item 是当前商品编号。
	item string
	// reasons 按请求顺序指定平台下架原因。
	reasons []string
}

// FetchOffShelfItems 模拟首屏中缺失、重复或发生变化的下架记录。
func (c *saleCatalog) FetchOffShelfItems(_ context.Context, _ string, page int) ([]mtop.OffShelfItem, bool, string, error) {
	if page != 1 || len(c.reasons) == 0 {
		return nil, false, "", nil
	}
	// label 为这次读取的下架原因。
	label := c.reasons[0]
	c.reasons = c.reasons[1:]
	// rows 只把同编号的记录交给原因判定。
	rows := []mtop.OffShelfItem{{ID: c.item, Reason: label}}
	if label == "重复" {
		rows = []mtop.OffShelfItem{{ID: c.item, Reason: "已售出"}, {ID: c.item, Reason: "主动下架"}}
	}
	if label == "其他" {
		rows[0] = mtop.OffShelfItem{ID: "other", Reason: "已售出"}
	}
	return rows, false, "", nil
}

// TestSoldRecovery 只在明确售出且全部检查通过时恢复同一编号一次。
func TestSoldRecovery(t *testing.T) {
	// tc 描述相邻两次目录读取、库存、资格变化及预期写入。
	for _, tc := range []struct {
		name    string
		reasons []string
		live    bool
		deny    int
		want    string
	}{
		{"延迟", nil, true, 0, "wait"},
		{"其他商品", []string{"其他"}, false, 0, "wait"},
		{"主动", []string{"主动下架"}, false, 0, "not_sold"},
		{"店小二", []string{"店小二下架"}, false, 0, "not_sold"},
		{"未知", []string{""}, false, 0, "not_sold"},
		{"冲突", []string{"重复"}, false, 0, "not_sold"},
		{"在售有货", []string{"已售出"}, true, 0, "wait"},
		{"改为主动", []string{"已售出", "主动下架"}, false, 0, "not_sold"},
		{"付款撤销", []string{"已售出", "已售出"}, false, 1, "cancelled"},
		{"节流期间下架", []string{"售出下架", "售出下架"}, false, 2, "write_unknown"},
		{"售罄", []string{"售出下架", "已售出"}, false, 0, "restored"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			// seller、g、value、id 是独立的模拟卖家、网关、凭证与商品。
			const seller = "2200000000001"
			// g 在内存中模拟闲鱼服务。
			g := mtopsim.New()
			// value 是模拟卖家的测试会话。
			value := g.AddAccount(seller, "测试卖家")
			// id 贯穿同一商品的售出、编辑与回读。
			id := g.AddItemWithStock(seller, "商品", "1.00", 1)
			if !tc.live {
				g.SellOut(id)
			}
			// c 返回指定目录，checks 控制资格变更时刻。
			c := &saleCatalog{g.Client(), id, tc.reasons}
			// 注入模拟传输会默认跳过账号节流。写入用例显式启用真实节流和发送前复核。
			if tc.deny == 2 || tc.want == "restored" {
				c.Pacer = mtop.NewPacer()
			}
			// checks 记录资格核验的次数。
			checks := 0
			// result、err 是复查结论和传输错误。
			result, _, err := checkSoldItem(context.Background(), c, value, id, func() bool { checks++; return checks != tc.deny })
			if result != tc.want {
				t.Fatalf("got %s err=%v", result, err)
			}
			// writes 是期望到达平台的编辑次数。
			writes := 0
			if tc.want == "restored" {
				writes = 1
				// row、ok 验证原编号已在售且只补一件。
				row, ok := g.Item(id)
				if !ok || !row.OnSale || row.Quantity != 1 || err != nil {
					t.Fatal("恢复后回读失败", err)
				}
			}
			if g.CallCount(mtopsim.APIItemEdit) != writes {
				t.Fatalf("意外编辑 %v", g.CallSequence())
			}
		})
	}
}
