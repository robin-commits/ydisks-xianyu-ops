package refunds

import (
	"testing"
	"time"
)

func TestIndependentRefundDetail(t *testing.T) {
	oid, rid := "12345678901234", "92345678901234"
	widget := func(render string, data map[string]any) any { return map[string]any{"render": render, "data": data} }
	status := map[string]any{"title": "已退款买家¥1.20"}
	node := map[string]any{"nodeStatus": "finish", "txt": "退款结束", "time": "2026-12-04 00:01:01"}
	d := map[string]any{"seller": true, "orderId": oid, "refundId": rid, "components": []any{widget("refundInfo", map[string]any{"refundAmount": "9.90", "refundAmountTitle": "申请金额"}), widget("refundStatusInfo", status), widget("nodeStatusInfo", map[string]any{"nodeStatusList": []any{node}})}}
	payload := map[string]any{"data": d}
	r := FromDetail(payload, oid, rid)
	if r == nil || r.Cents != 120 || r.SettledAt.UTC().Format(time.RFC3339) != "2026-12-03T16:01:01Z" {
		t.Fatal(r)
	}
	if FromDetail(payload, oid, oid) != nil {
		t.Fatal("mismatched case")
	}
	status["title"] = "已申请退款¥9.90"
	if FromDetail(payload, oid, rid) != nil {
		t.Fatal("application")
	}
	status["title"] = "已退款买家¥1.20"
	node["nodeStatus"] = "processing"
	if FromDetail(payload, oid, rid) != nil {
		t.Fatal("unfinished")
	}
	node["nodeStatus"] = "finish"
	d["seller"] = false
	if FromDetail(payload, oid, rid) != nil {
		t.Fatal("buyer")
	}
}

func TestHistoryOrderIsBoundToSellerConversation(t *testing.T) {
	m := func(id, cid, tag string) any {
		return map[string]any{"message": map[string]any{"cid": cid + "@goofish", "extension": map[string]any{"bizTag": `{"taskName":"` + tag + `"}`, "reminderUrl": "fleamarket://order_detail?id=" + id}}}
	}
	a, b := "123456789012345", "923456789012345"
	body := map[string]any{"userMessageModels": []any{m(a, "4", "已付款_卖家"), m(b, "3", "已付款_卖家"), m(b, "4", "买家")}}
	if HistoryOrderID(body, "4") != a {
		t.Fatal("missing seller order")
	}
	body["userMessageModels"] = append(arr(body["userMessageModels"]), m(b, "4", "待发货_卖家"))
	if HistoryOrderID(body, "4") != "" {
		t.Fatal("ambiguous")
	}
}
