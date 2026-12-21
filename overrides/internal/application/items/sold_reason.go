package items

import "strings"

// ConfirmedSoldReason 只接受卖家目录明确的售出文案。混合提示、手动下架、违规与无原因都不放行。
func ConfirmedSoldReason(reason string) bool {
	switch strings.TrimSpace(reason) {
	case "售出下架", "已售出", "已卖出", "因售出下架", "售出自动下架", "宝贝已售出", "商品已售出", "售出后自动下架", "已售出下架":
		return true
	}
	return false
}

// NextSoldCheck 在付款后第 30 秒首次读取。只对仍待确认的商品安排下一次，错过的时间点不补发请求。
func NextSoldCheck(paid, now int64, step int) int64 {
	if step == 0 && now < paid+120 {
		return paid + 120
	}
	if step < 2 && now < paid+300 {
		return paid + 300
	}
	return 0
}
