package server

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"xianyu-go/internal/itemcontent"
)

// contentPortStub 核对实际 HTTP 路由传入的账号、商品和字段。
type contentPortStub struct {
	itemStockPortStub
	writes int
	reads  []bool
}

func (p *contentPortStub) ItemContent(_ context.Context, user int64, account, id string, includeCategories bool, revision string, u *itemcontent.Update) (itemcontent.Snapshot, error) {
	if user <= 0 || account != "acc1" || id != "item-1" {
		return itemcontent.Snapshot{}, itemcontent.ErrInvalid
	}
	fields := itemcontent.Fields{Title: "原商品", Description: "实际描述", Price: "6.66"}
	if u == nil {
		p.reads = append(p.reads, includeCategories)
	} else {
		p.writes++
		if u.Expected != fields {
			return itemcontent.Snapshot{}, itemcontent.ErrChanged
		}
		fields = u.Desired
	}
	return itemcontent.Snapshot{Fields: fields, Category: "素材"}, nil
}

// TestSellerItemContentContract 验证读取和编辑接口契约，拒绝漏传描述或使用过时资料。
func TestSellerItemContentContract(t *testing.T) {
	s, _, close := newTestServer(t)
	defer close()
	p := &contentPortStub{}
	s.applications.itemStock = p
	h := s.Router()
	cookie := loginHelper(t, h)
	for _, test := range []struct {
		method, body string
		status       int
	}{
		{http.MethodGet, "", 200},
		{http.MethodPut, `{"expected":{"title":"原商品","description":"实际描述","price":"6.66"},"desired":{"title":"新商品","description":"","price":"7.66"}}`, 200},
		{http.MethodPut, `{"expected":{"title":"原商品","description":"实际描述","price":"6.66"},"desired":{"title":"新商品","price":"7.66"}}`, 400},
		{http.MethodPut, `{"expected":{"title":"已变动","description":"实际描述","price":"6.66"},"desired":{"title":"新商品","description":"新描述","price":"7.66"}}`, 409},
	} {
		r := httptest.NewRequest(test.method, "/api/v1/items/acc1/item-1/content", strings.NewReader(test.body))
		r.AddCookie(cookie)
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, r)
		if rec.Code != test.status {
			t.Fatalf("HTTP %d %s", rec.Code, rec.Body.String())
		}
		if test.status == 200 {
			assertOpenAPISuccessResponse(t, r, rec)
		}
	}
	for _, query := range []string{"false", "invalid"} {
		r := httptest.NewRequest(http.MethodGet, "/api/v1/items/acc1/item-1/content?include_categories="+query, nil)
		r.AddCookie(cookie)
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, r)
		if (query == "false" && rec.Code != 200) || (query == "invalid" && rec.Code != 400) {
			t.Fatalf("%s: HTTP %d", query, rec.Code)
		}
	}
	if len(p.reads) != 2 || !p.reads[0] || p.reads[1] {
		t.Fatalf("实际读取模式: %v", p.reads)
	}
	if p.writes != 2 {
		t.Fatalf("不完整资料不应送至平台: %d", p.writes)
	}
}
