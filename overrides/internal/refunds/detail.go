package refunds

import (
	"html"
	"regexp"
	"strings"
	"time"

	"xianyu-go/internal/money"
)

var settledTitle = regexp.MustCompile(`^已退款买家\s*[¥￥]\s*([0-9]+(?:\.[0-9]{1,2})?)\s*(?:元)?$`)

// FromDetail reads the amount actually returned and the platform's final settlement
// time. The refundInfo component also contains the original requested amount.
func FromDetail(payload map[string]any, orderID, refundID string) *Receipt {
	d := obj(payload["data"])
	if !digits.MatchString(orderID) || !digits.MatchString(refundID) || d["seller"] != true || str(d["orderId"]) != orderID || str(d["refundId"]) != refundID {
		return nil
	}
	var receipt Receipt
	receipt.ID = refundID
	for _, component := range arr(d["components"]) {
		widget := obj(component)
		data := obj(widget["data"])
		switch str(widget["render"]) {
		case "refundStatusInfo":
			title := strings.TrimSpace(html.UnescapeString(str(data["title"])))
			match := settledTitle.FindStringSubmatch(title)
			if len(match) != 2 {
				return nil
			}
			cents, err := money.ParseOrderAmountCents(match[1])
			if err != nil || cents <= 0 || (receipt.Cents != 0 && receipt.Cents != cents) {
				return nil
			}
			receipt.Cents = cents
		case "nodeStatusInfo":
			for _, node := range arr(data["nodeStatusList"]) {
				step := obj(node)
				if str(step["txt"]) != "退款结束" || str(step["nodeStatus"]) != "finish" {
					continue
				}
				at, err := time.ParseInLocation("2006-01-02 15:04:05", str(step["time"]), time.FixedZone("Asia/Shanghai", 8*3600))
				if err != nil || (!receipt.SettledAt.IsZero() && !receipt.SettledAt.Equal(at)) {
					return nil
				}
				receipt.SettledAt = at
			}
		}
	}
	if receipt.Cents == 0 || receipt.SettledAt.IsZero() {
		return nil
	}
	return &receipt
}
