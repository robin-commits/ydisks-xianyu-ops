package mtop

import (
	"context"
	"encoding/json"
	"net/http"
	"testing"
	"time"
	"xianyu-go/internal/itemcontent"
)

// TestSellerEditorCategoryCard 验证卖家编辑器读取当前商品的实际分类卡，并在分类不可用时保留正文。
func TestSellerEditorCategoryCard(t *testing.T) {
	for _, unavailable := range []bool{false, true} {
		// category 返回一条闲鱼分类卡选项，两条选项可以共享基础类目 ID。
		category := func(channel, name string) map[string]any {
			return map[string]any{"catId": "10", "channelCatId": channel, "catName": name}
		}
		current := category("20", "原分类")
		alternative := category("30", "另一分类")
		// requestCount 用于确认打开编辑器只读取一次详情和一次分类卡。
		requestCount := 0
		imageURL := "https://images.example.org/sample.jpg"
		client := &ClientImpl{HTTPClient: &http.Client{Transport: &dispatchTransport{handlers: map[string]http.HandlerFunc{
			"mtop.idle.pc.idleitem.editDetail": func(w http.ResponseWriter, _ *http.Request) {
				requestCount++
				_ = json.NewEncoder(w).Encode(map[string]any{"ret": []string{"SUCCESS::调用成功"}, "data": map[string]any{"itemId": "sample", "itemStatus": "0", "quantity": "1", "itemTextDTO": map[string]any{"title": "资料", "desc": "原商品文案"}, "itemPriceDTO": map[string]any{"priceInCent": "99"}, "itemCatDTO": current, "imageInfoDOList": []any{map[string]any{"url": imageURL}}}})
			},
			"mtop.taobao.idle.kgraph.property.recommend": func(w http.ResponseWriter, r *http.Request) {
				requestCount++
				var body map[string]any
				if err := json.Unmarshal([]byte(r.FormValue("data")), &body); err != nil {
					t.Fatal(err)
				}
				if body["description"] != "原商品文案" || body["channelCatId"] != "20" || len(body["imageInfos"].([]any)) != 1 {
					t.Fatal("缺少当前商品上下文")
				}
				if unavailable {
					w.WriteHeader(http.StatusBadGateway)
					return
				}
				_ = json.NewEncoder(w).Encode(map[string]any{"ret": []string{"SUCCESS::调用成功"}, "data": map[string]any{"cardList": []any{map[string]any{"cardData": map[string]any{"propertyId": "-10000", "valuesList": []any{current, alternative, alternative}}}}}})
			},
		}}}}
		cache := &SellerCategoryCache{}
		scope := SellerEditorScope{UserID: 1, Account: "acc", Item: "sample"}
		read := func(include bool, revision string) (itemcontent.Snapshot, error) {
			s, _, err := cache.Read(context.Background(), client, itemEditTestCookies, scope, include, revision)
			return s, err
		}
		detail, err := read(false, "")
		if err != nil || detail.CategoryRevision == "" || requestCount != 1 || detail.Description != "原商品文案" || len(detail.CategoryOptions) != 0 {
			t.Fatalf("详情读取不应等待类目: count=%d err=%v", requestCount, err)
		}
		result, err := read(true, detail.CategoryRevision)
		if err != nil || requestCount != 2 || result.ChannelID != "20" || result.Description != "原商品文案" || result.CategoryUnavailable != unavailable {
			t.Fatalf("count=%d snapshot=%+v err=%v", requestCount, result, err)
		}
		if !unavailable && (len(result.CategoryOptions) != 2 || result.CategoryOptions[1].ChannelCatID != "30") {
			t.Fatalf("分类卡解析错误: %+v", result.CategoryOptions)
		}
		reopened, err := read(false, "")
		if err != nil || requestCount != 3 || reopened.CategoryRevision != detail.CategoryRevision {
			t.Fatalf("重新打开应实时核对同商品: %d %v", requestCount, err)
		}
		again, err := read(true, reopened.CategoryRevision)
		if err != nil || again.CategoryUnavailable != unavailable || (!unavailable && (len(again.CategoryOptions) != 2 || requestCount != 3)) || (unavailable && requestCount != 4) {
			t.Fatalf("只能缓存成功的推荐: %+v calls=%d", again, requestCount)
		}
		imageURL = "https://images.example.org/changed.jpg"
		changed, err := read(false, "")
		if err != nil || changed.CategoryRevision == detail.CategoryRevision {
			t.Fatal("平台图片变化必须产生新的类目快照标识")
		}
		count := requestCount
		if _, err := read(true, changed.CategoryRevision); err != nil || requestCount != count+1 {
			t.Fatal("图片变化后的推荐不能复用旧结果")
		}
		detail = changed

		before := requestCount
		scope.Account = "other"
		if _, err := read(true, detail.CategoryRevision); err != nil || requestCount != before+2 {
			t.Fatal("不同账号不可命中已缓存推荐")
		}
		key := sellerCategoryKey{scope, "1"}
		entry := cache.entries[key]
		entry.expires = time.Now().Add(-time.Second)
		cache.entries[key] = entry
		if _, err := read(true, detail.CategoryRevision); err != nil || requestCount != before+4 {
			t.Fatal("过期应重读详情和类目")
		}
		cache.Invalidate(scope, itemEditTestCookies)
		if _, ok := cache.lookup(key, detail.CategoryRevision); ok {
			t.Fatal("保存后应丢弃原快照")
		}

	}
}
