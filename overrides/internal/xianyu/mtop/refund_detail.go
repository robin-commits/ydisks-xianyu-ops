package mtop

import (
	"context"
	"xianyu-go/internal/refunds"
)

// FetchSellerRefund reads one official refund detail with the account's existing session.
func (c *ClientImpl) FetchSellerRefund(ctx context.Context, cookies, orderID, refundID string) (*refunds.Receipt, error) {
	const api = "mtop.taobao.idle.refund.detail"
	const endpoint = "https://h5api.m.goofish.com/h5/" + api + "/1.0/"
	data, _, status, err := c.callMTopOnce(ctx, cookies, endpoint, api, "1.0", "", "", "", map[string]string{"orderId": orderID, "refundId": refundID})
	if err != nil {
		return nil, err
	}
	if ret := retFromDecoded(data); !hasMTopSuccess(ret) {
		return nil, c.mtopResponseFailure("退款详情", status, ret, "")
	}
	payload, _ := data["data"].(map[string]any)
	return refunds.FromDetail(payload, orderID, refundID), nil
}
