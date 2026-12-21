package items

import "testing"

// TestSoldBoundaries 校验精确文案和以付款时刻为基准的有限检查窗口。
func TestSoldBoundaries(t *testing.T) {
	// bad 不允许使用关键词子串、库存或混合提示推断售出。
	for _, bad := range []string{"", "下架", "主动下架", "店小二下架", "已售出，违规下架", "已下架", "库存为0", "未售出", "已卖出/手动下架"} {
		if ConfirmedSoldReason(bad) {
			t.Fatalf("错误放行 %q", bad)
		}
	}
	if !ConfirmedSoldReason(" 售出下架 ") || NextSoldCheck(1000, 1031, 0) != 1120 || NextSoldCheck(1000, 1121, 1) != 1300 ||
		NextSoldCheck(1000, 1121, 0) != 1300 || NextSoldCheck(1000, 1300, 1) != 0 || NextSoldCheck(1000, 1301, 2) != 0 {
		t.Fatal("复查时刻错误")
	}
}
