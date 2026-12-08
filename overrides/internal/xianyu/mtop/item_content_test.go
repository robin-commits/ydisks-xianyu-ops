package mtop

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"testing"

	"xianyu-go/internal/itemcontent"
)

// TestSellerItemContentWriteThrough 验证线上编辑路径、真实描述、并发保护、拒绝反馈，以及只写一次。
func TestSellerItemContentWriteThrough(t *testing.T) {
	for _, mode := range []string{"success", "conflict", "refused", "description_lag"} {
		t.Run(mode, func(t *testing.T) {
			current := map[string]any{"itemId": "original", "itemStatus": "0", "quantity": "7", "itemTextDTO": map[string]any{"title": "原商品", "titleDescSeparate": false, "desc": "原商品\n原描述", "extra": "keep"}, "itemPriceDTO": map[string]any{"priceInCent": "120", "origPriceInCent": "500"}, "itemPostFeeDTO": map[string]any{"canFreeShipping": "true"}}
			writes := 0
			client := &ClientImpl{HTTPClient: &http.Client{Transport: &dispatchTransport{handlers: map[string]http.HandlerFunc{
				"mtop.idle.pc.idleitem.editDetail": func(w http.ResponseWriter, _ *http.Request) {
					_ = json.NewEncoder(w).Encode(map[string]any{"ret": []string{"SUCCESS::调用成功"}, "data": current})
				},
				"mtop.idle.pc.idleitem.edit": func(w http.ResponseWriter, r *http.Request) {
					writes++
					var payload map[string]any
					if err := json.Unmarshal([]byte(r.FormValue("data")), &payload); err != nil {
						t.Fatal(err)
					}
					if payload["itemId"] != "original" || payload["quantity"] != "7" || mapFromAny(payload["itemTextDTO"])["extra"] != "keep" || mapFromAny(payload["itemPriceDTO"])["origPriceInCent"] != "500" {
						t.Fatal("原商品字段丢失")
					}
					if mode == "refused" {
						_, _ = io.WriteString(w, `{"ret":["SUCCESS::调用成功"],"data":{"success":false,"message":"reject"}}`)
						return
					}
					current = payload
					if mode == "description_lag" {
						mapFromAny(current["itemTextDTO"])["desc"] = "原描述"
					}
					_, _ = io.WriteString(w, `{"ret":["SUCCESS::调用成功"],"data":{"success":true}}`)
				},
			}}}}
			source, _, err := client.ReadItemContent(context.Background(), itemEditTestCookies, "original")
			if err != nil || source.Description != "原描述" {
				t.Fatalf("read=%+v err=%v", source, err)
			}
			desired := itemcontent.Fields{Title: "新商品", Description: "新描述\n第二行", Price: "2.00"}
			expected := source.Fields
			if mode == "conflict" {
				expected.Title = "过时标题"
			}
			out, _, err := client.SaveItemContent(context.Background(), itemEditTestCookies, "original", itemcontent.Update{Expected: expected, Desired: desired})
			switch mode {
			case "success":
				if err != nil || writes != 1 || out.Fields != desired {
					t.Fatalf("saved=%+v writes=%d err=%v", out, writes, err)
				}
			case "conflict":
				if !errors.Is(err, itemcontent.ErrChanged) || writes != 0 {
					t.Fatalf("writes=%d err=%v", writes, err)
				}
			case "refused":
				if err == nil || writes != 1 {
					t.Fatalf("writes=%d err=%v", writes, err)
				}
			case "description_lag":
				if !errors.Is(err, itemcontent.ErrUnverified) || writes != 1 {
					t.Fatalf("writes=%d err=%v", writes, err)
				}
			}
		})
	}
}
