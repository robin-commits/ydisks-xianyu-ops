package refunds

import (
	"encoding/json"
	"testing"
	"time"
)

func TestSellerReceiptUsesExplicitReturnedMoney(t *testing.T) {
	raw := `{"seller":true,"utArgs":{"orderId":"12345678901234","orderStatusName":"退款成功"},"bottomBarVO":{"buttonList":[{"clickEvent":{"data":{"url":"https://h5.m.goofish.com/refund?orderId=12345678901234&refundId=998877665544"}}}]},"components":[{"render":"orderStatusVO","data":{"orderStatusInfo":{"title":"交易关闭，退款","descRichText":[{"text":"￥2.80"},{"text":"退款已退回买家"}]}}},{"render":"orderInfoVO","data":{"priceInfo":{"amount":{"value":"9.00"}},"orderInfoList":[{"title":"交易关闭时间","value":"2026-12-06 00:04:29"}]}}]}`
	var data map[string]any
	_ = json.Unmarshal([]byte(raw), &data)
	r := ParseReceipt(data, "12345678901234")
	if r == nil || r.Cents != 280 || r.SettledAt.UTC().Format(time.RFC3339) != "2026-12-05T16:04:29Z" {
		t.Fatal(r)
	}
	if ParseReceipt(data, "12345678901235") != nil {
		t.Fatal("wrong order")
	}
	obj(data["utArgs"])["orderStatusName"] = "退款处理中"
	if ParseReceipt(data, "12345678901234") != nil {
		t.Fatal("unsettled")
	}
}
func TestSellerNoticeOnly(t *testing.T) {
	msg := `{"body":[{"message":{"cid":"1@goofish","createAt":1796500000000,"messageId":"one","extension":{"reminderContent":"[退款成功，钱款已原路退返]","bizTag":"{\"taskName\":\"退款成功钱款退回_卖家\"}"}}}]}`
	n := Notices(msg)
	if len(n) != 1 || n[0].ID != "one" || n[0].Chat != "1" {
		t.Fatal(n)
	}
	if len(Notices(`{"content":`+msg+`}`)) != 0 {
		t.Fatal("user content")
	}
}
