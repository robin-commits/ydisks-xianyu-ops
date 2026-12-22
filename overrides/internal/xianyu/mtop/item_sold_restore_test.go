package mtop

import "testing"

// TestSoldDetailSignals 验证从平台原始详情解析出的状态和库存。下架原因由调用者另行核对。
func TestSoldDetailSignals(t *testing.T) {
	// tc 包括编辑接口的字符串与数字格式以及缺失、不可信的库存。
	for _, tc := range []struct {
		state, qty any
		want       bool
	}{
		{float64(1), float64(0), true}, {"1", "0", true}, {"-2", 0, true}, {"1", 1, false}, {"0", 0, false},
		{"-9", 0, false}, {"", 0, false}, {"1", nil, false}, {"1", "未知", false}, {"1", 0.5, false},
	} {
		// d、err 使用真实平台解析器，避免用缺省的零值库存伪造售罄。
		d, err := parseItemEditDetail(map[string]any{"data": map[string]any{"itemId": "item", "itemStatus": tc.state, "quantity": tc.qty}})
		if err != nil || SoldOutDetail(d, "item") != tc.want || SoldOutDetail(d, "other") {
			t.Errorf("状态=%v 库存=%v 预期=%v 错误=%v", tc.state, tc.qty, tc.want, err)
		}
	}
	// sku 用于依次验证零库存、缺少库存和部分规格在售。
	sku := map[string]any{"skuId": "b", "quantity": "0"}
	// snapshot 的顶层库存保持零，防止规格库存缺失时仅看顶层值。
	snapshot := map[string]any{"data": map[string]any{"itemId": "item", "itemStatus": "1", "quantity": 0,
		"itemSkuList": []any{map[string]any{"skuId": "a", "quantity": 0}, sku}}}
	// check 核对每行规格的原始字段。
	check := func(want bool) {
		t.Helper()
		// d、err 对应解析后的规格及字段错误。
		d, err := parseItemEditDetail(snapshot)
		if err != nil || SoldOutDetail(d, "item") != want {
			t.Fatalf("多规格预期 %v 错误 %v", want, err)
		}
	}
	check(true)
	delete(sku, "quantity")
	check(false)
	sku["quantity"] = 2
	check(false)
}
