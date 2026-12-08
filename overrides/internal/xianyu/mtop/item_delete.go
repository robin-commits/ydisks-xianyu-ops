package mtop

import (
	"context"
	"errors"
	"strings"
)

// ErrItemDeleteRequiresOffShelf 表示平台未确认该商品已下架，未发出删除请求。
var ErrItemDeleteRequiresOffShelf = errors.New("仅可删除已下架的闲鱼商品")

// DeleteOffShelfItem 校验卖家编辑详情并提交一次闲鱼网页端的删除操作。
func (c *ClientImpl) DeleteOffShelfItem(ctx context.Context, cookies, itemID string) (string, error) {
	// detail、err 是卖家线上编辑详情及读取错误。
	detail, err := c.FetchItemEditDetail(ctx, cookies, itemID)
	if err != nil {
		return "", err
	}
	if detail.ItemID != itemID {
		return "", ErrItemEditDetailUnusable
	}
	if strings.TrimSpace(detail.Status) != "-2" {
		return "", ErrItemDeleteRequiresOffShelf
	}
	if detail.UpdatedCookies != "" {
		cookies = detail.UpdatedCookies
	}
	// api、endpoint 是闲鱼商品页卖家删除动作使用的协议端点。
	const api = "com.taobao.idle.item.delete"
	const endpoint = "https://h5api.m.goofish.com/h5/com.taobao.idle.item.delete/1.1/"
	// decoded、updated、status、err 是单次删除提交的结果，不自动重试。
	decoded, updated, status, err := c.callMTopOnce(ctx, cookies, endpoint, api, "1.1",
		"a21ybx.item.0.0", "a21ybx.item.0.0", "xianyu_item_delete", map[string]string{"itemId": itemID})
	if err != nil {
		return "", err
	}
	// ret 是平台删除动作的业务结果。
	ret := retFromDecoded(decoded)
	if !hasMTopSuccess(ret) {
		return "", c.mtopResponseFailure(api, status, ret, "平台未确认商品删除")
	}
	if itemEditBusinessFailure(mapFromAny(decoded["data"])) != "" {
		return "", errors.New("闲鱼拒绝删除商品")
	}
	if updated == "" {
		updated = detail.UpdatedCookies
	}
	return updated, nil
}
