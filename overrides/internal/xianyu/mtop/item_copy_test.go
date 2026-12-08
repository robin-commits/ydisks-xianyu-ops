package mtop

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"testing"
)

// TestCopyFieldsUsesOnSaleStatus 验证同步使用平台在售值 0 并保留所有图片及描述换行。
func TestCopyFieldsUsesOnSaleStatus(t *testing.T) {
	// data 保存线上常见的在售商品编辑结构。
	var data map[string]any
	if err := json.Unmarshal([]byte(`{"data":{"itemId":"item-1","itemStatus":"0","quantity":"3","itemTextDTO":{"title":"资料","titleDescSeparate":false,"desc":"资料\n描述\n第二行"},"itemPriceDTO":{"priceInCent":"120"},"imageInfoDOList":[{"url":"//example.org/first.jpg"},{"url":"http://example.org/second.jpg"}]}}`), &data); err != nil {
		t.Fatal(err)
	}
	// detail、err 是平台详情及其解析结果。
	detail, err := parseItemEditDetail(data)
	if err != nil {
		t.Fatal(err)
	}
	// fields 是预检使用的完整复制资料。
	fields, err := detail.CopyFields("item-1")
	if err != nil || fields.Title != "资料" || fields.Description != "描述\n第二行" || fields.Quantity != 3 ||
		fields.PriceCents != 120 || len(fields.Images) != 2 || fields.Images[0] != "https://example.org/first.jpg" || fields.Images[1] != "https://example.org/second.jpg" {
		t.Fatalf("在售商品解析失败: %+v, %v", fields, err)
	}
	detail.Status = "-2"
	if _, err := detail.CopyFields("item-1"); err == nil {
		t.Fatal("应该拒绝下架商品")
	}
}

// TestReplaceItemContentKeepsIDAndStock 验证覆盖同步只调用原商品编辑并保留已有库存。
func TestReplaceItemContentKeepsIDAndStock(t *testing.T) {
	// edits 保存最终编辑的载荷数量。
	edits := 0
	// ready 表示图片已上传并通过最终提交闸门。
	ready := false
	// client 模拟真实客户端的读、上传及编辑接口。
	client := &ClientImpl{HTTPClient: &http.Client{Transport: &dispatchTransport{handlers: map[string]http.HandlerFunc{
		"mtop.idle.pc.idleitem.editDetail": func(w http.ResponseWriter, _ *http.Request) {
			if edits > 0 {
				_, _ = io.WriteString(w, `{"ret":["SUCCESS::调用成功"],"data":{"itemId":"existing","itemStatus":"0","quantity":"7","itemTextDTO":{"title":"新标题"},"itemPriceDTO":{"priceInCent":"120"},"itemPostFeeDTO":{"canFreeShipping":"true"}}}`)
				return
			}
			_, _ = io.WriteString(w, `{"ret":["SUCCESS::调用成功"],"data":{"itemId":"existing","itemStatus":"0","quantity":"7","itemTextDTO":{"title":"旧标题"},"itemPriceDTO":{"priceInCent":"100","origPriceInCent":"300"},"itemPostFeeDTO":{"canFreeShipping":"true"}}}`)
		},
		"_upload": func(w http.ResponseWriter, _ *http.Request) {
			_, _ = io.WriteString(w, `{"object":{"url":"https://img.example/cover.jpg","pix":"800x600"}}`)
		},
		"mtop.idle.pc.idleitem.edit": func(w http.ResponseWriter, req *http.Request) {
			edits++
			if !ready {
				t.Fatal("编辑前应通过提交闸门")
			}
			// data 是实际提交给闲鱼编辑接口的载荷。
			var data map[string]any
			if err := json.Unmarshal([]byte(req.FormValue("data")), &data); err != nil {
				t.Fatal(err)
			}
			if data["itemId"] != "existing" || data["quantity"] != "7" || data["itemStatus"] != "0" ||
				mapFromAny(data["itemTextDTO"])["title"] != "新标题" || mapFromAny(data["itemPriceDTO"])["priceInCent"] != "120" {
				t.Fatalf("编辑载荷错误: %+v", data)
			}
			_, _ = io.WriteString(w, `{"ret":["SUCCESS::调用成功"],"data":{"success":true}}`)
		},
	}}}}
	// result 和 err 是覆盖同步结果和错误。
	result, err := client.ReplaceItemContent(context.Background(), itemEditTestCookies, "existing", PublishItemRequest{
		Title: "新标题", Description: "新文案", PriceCents: 120, Quantity: 1,
		Images:        []PublishImage{{Filename: "p1.png", ContentType: "image/png", Data: tinyPNG(t)}},
		BeforePublish: func(context.Context) error { ready = true; return nil },
	})
	if err != nil || result.ItemID != "existing" || result.Quantity != 7 || edits != 1 {
		t.Fatalf("预期只编辑原商品一次: %+v %v", result, err)
	}
}
