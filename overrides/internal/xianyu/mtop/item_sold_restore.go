package mtop

import (
	"context"
	"strings"
	"sync/atomic"
)

// SoldOutDetail 仅用于已在卖家目录确认售出的原商品。编辑详情可能返回 1 或 -2，
// 两者都必须有明确的零库存。状态码本身不能证明下架原因。
func SoldOutDetail(d *ItemEditDetail, id string) bool {
	if d == nil || id == "" || d.ItemID != id || d.Quantity != 0 {
		return false
	}
	switch strings.TrimSpace(d.Status) {
	case "1", "-2":
	default:
		return false
	}
	if !d.MultiSpec {
		return mtopString(d.raw["quantity"]) == "0"
	}
	// rows 是平台的原始规格列表，必须与已解析规格逐一对应。
	rows, ok := d.raw["itemSkuList"].([]any)
	if !ok || len(rows) == 0 || len(rows) != len(d.SKUs) {
		return false
	}
	// row 中每一行都必须有独立的明确零库存。
	for _, row := range rows {
		if mtopString(mapFromAny(row)["quantity"]) != "0" {
			return false
		}
	}
	return true
}

// soldGuardKey 只用于售出恢复提交，普通编辑、手动上架和所有读请求均不带此标记。
type soldGuardKey struct{}

// soldGuard 在节流结束后复核最新状态，同时禁止重发，包括签名刷新重试或重定向。
type soldGuard struct {
	// used 表示该提交已经消耗了唯一的发送机会。
	used atomic.Bool
	// valid 只查询本地，不递归发起平台请求。
	valid func() bool
}

// SubmitSoldItem 仅提交调用方已核实售出原因的最新零库存快照。手动上架仍走原来的入口。
func (c *ClientImpl) SubmitSoldItem(ctx context.Context, value string, id string, d *ItemEditDetail, valid func() bool) (string, error) {
	if valid == nil || !SoldOutDetail(d, id) {
		return "", ErrItemStockChanged
	}
	// payload、restored、err 保留编辑字段并复用既有最小补量逻辑。
	payload, restored, err := buildItemRelistPayload(d, id)
	if err != nil {
		return "", err
	}
	if !restored {
		return "", ErrItemStockChanged
	}
	// snapshot 将第二次核对下架目录后取得的会话带到写请求。
	snapshot := *d
	snapshot.UpdatedCookies = value
	ctx = context.WithValue(ctx, soldGuardKey{}, &soldGuard{valid: valid})
	// updated 是通过平台业务回执校验后的会话。
	_, _, updated, err := c.submitItemEdit(ctx, value, &snapshot, id, payload)
	return updated, err
}
