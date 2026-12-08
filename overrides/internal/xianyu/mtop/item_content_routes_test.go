package mtop

import (
	"context"
	"encoding/json"
	"net/http"
	"testing"
	"xianyu-go/internal/itemcontent"
)

// TestSellerItemContentRoutes 用云端记录的业务码验证卖家编辑入口、降价入口、类目核对和拒绝后的行为。
func TestSellerItemContentRoutes(t *testing.T) {
	for _, scenario := range []string{"lead_text", "pc_price", "markdown", "category", "category_channel", "category_conflict", "seller_reject", "network"} {
		t.Run(scenario, func(t *testing.T) {
			old := itemcontent.Fields{Title: "原商品", Description: "原段落", Price: "0.80"}
			change := itemcontent.Update{Expected: old, Desired: old}
			dto := map[string]any{"title": "原商品", "desc": "原商品\n原段落", "titleDescSeparate": false, "richTextDesc": `{"version":1,"children":[{"type":"Element","children":[{"type":"Text","text":"原商品"}]},{"type":"Element","children":[{"type":"Text","text":"原段落"}]}]}`}
			row := map[string]any{"itemId": "item", "itemStatus": "0", "quantity": "1", "itemTextDTO": dto, "itemPriceDTO": map[string]any{"priceInCent": "80"}, "itemCatDTO": map[string]any{"catId": "10", "catName": "原类目", "channelCatId": "20"}}
			pc, seller, markdown := 0, 0, 0
			reply := func(w http.ResponseWriter, ret string, data any) {
				_ = json.NewEncoder(w).Encode(map[string]any{"ret": []string{ret}, "data": data})
			}
			payload := func(r *http.Request) map[string]any {
				var data map[string]any
				if err := json.Unmarshal([]byte(r.FormValue("data")), &data); err != nil {
					t.Fatal(err)
				}
				return data
			}
			client := &ClientImpl{HTTPClient: &http.Client{Transport: &dispatchTransport{handlers: map[string]http.HandlerFunc{
				"mtop.idle.pc.idleitem.editDetail": func(w http.ResponseWriter, _ *http.Request) { reply(w, "SUCCESS::调用成功", row) },
				"mtop.idle.pc.idleitem.edit": func(w http.ResponseWriter, r *http.Request) {
					pc++
					switch scenario {
					case "category", "category_channel":
						row = payload(r)
						reply(w, "SUCCESS::调用成功", map[string]any{"success": true})
					case "network":
						w.WriteHeader(503)
					case "lead_text":
						reply(w, "FAIL_BIZ_LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH::请从我发布的编辑", nil)
					default:
						reply(w, "FAIL_BIZ_PC_NOT_SUPPORT_PUBLISH_OR_EDIT::不支持网页编辑", nil)
					}
				},
				"mtop.idle.idleitem.edit": func(w http.ResponseWriter, r *http.Request) {
					seller++
					if scenario == "seller_reject" {
						reply(w, "FAIL_BIZ_PC_NOT_SUPPORT_PUBLISH_OR_EDIT::不支持编辑", nil)
						return
					}
					row = payload(r)
					if row["itemId"] != "item" || row["quantity"] != "1" {
						t.Fatal("改动了其他商品或库存")
					}
					if scenario == "lead_text" {
						text := mapFromAny(row["itemTextDTO"])
						var rich map[string]any
						if err := json.Unmarshal([]byte(text["richTextDesc"].(string)), &rich); err != nil {
							t.Fatal(err)
						}
						blocks := rich["children"].([]any)
						if text["desc"] != "原商品\n新段落\n第二行" || len(blocks) != 3 || mapFromAny(mapFromAny(blocks[2])["children"].([]any)[0])["text"] != "第二行" {
							t.Fatalf("正文或富文本不完整: %v", text)
						}
					}
					reply(w, "SUCCESS::调用成功", map[string]any{"success": true})
				},
				"mtop.taobao.idle.fast.markdown": func(w http.ResponseWriter, r *http.Request) {
					markdown++
					data := payload(r)
					if data["itemId"] != "item" || data["amount"] != float64(66) {
						t.Fatalf("降价参数错误: %v", data)
					}
					mapFromAny(row["itemPriceDTO"])["priceInCent"] = "66"
					reply(w, "SUCCESS::调用成功", map[string]any{"result": true})
				},
			}}}}
			switch scenario {
			case "lead_text":
				change.Desired.Description = "新段落\n第二行"
			case "markdown":
				change.Desired.Price = "0.66"
			case "category", "category_channel", "category_conflict":
				change.CategoryChange = &itemcontent.CategoryChange{ExpectedID: "10", Target: itemcontent.Category{CatID: "30", CatName: "新类目", ChannelCatID: "40"}}
				if scenario == "category_channel" {
					change.CategoryChange.Target.CatID = "10"
					change.CategoryChange.ExpectedChannelID = "20"
				}
				if scenario == "category_conflict" {
					change.CategoryChange.ExpectedID = "11"
				}
			default:
				change.Desired.Price = "0.88"
			}
			out, _, err := client.SaveItemContent(context.Background(), itemEditTestCookies, "item", change)
			wantError := scenario == "seller_reject" || scenario == "network" || scenario == "category_conflict"
			if (err != nil) != wantError || (!wantError && change.Desired != out.Fields) {
				t.Fatalf("out=%+v,err=%v", out, err)
			}
			wantPC, wantSeller, wantMarkdown := 1, 0, 0
			switch scenario {
			case "lead_text", "pc_price", "seller_reject":
				wantSeller = 1
			case "category_conflict":
				wantPC = 0
			case "markdown":
				wantPC, wantMarkdown = 0, 1
			}
			if pc != wantPC || seller != wantSeller || markdown != wantMarkdown {
				t.Fatalf("错误提交次数 PC=%d 卖家=%d 降价=%d", pc, seller, markdown)
			}
			if scenario == "category_channel" && (out.CategoryID != "10" || out.ChannelID != "40") {
				t.Fatalf("未切换频道类目: %+v", out)
			}
			if scenario == "category" && (out.CategoryID != "30" || out.Category != "新类目") {
				t.Fatalf("类目未更新 %+v", out)
			}
		})
	}
}
