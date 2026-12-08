package adapter

import (
	"context"
	"errors"
	"testing"
	"xianyu-go/internal/db"
	"xianyu-go/internal/xianyu/mtop"
)

// staleSellerLists 模拟平台确认操作后列表仍旧展示下架商品的情况。
type staleSellerLists struct {
	relistClientStub
	activeReads, offReads int
}

func (c *staleSellerLists) FetchAllItems(context.Context, string, int, int) (*mtop.ItemListResult, error) {
	c.activeReads++
	return &mtop.ItemListResult{}, nil
}
func (c *staleSellerLists) FetchOffShelfItems(context.Context, string, int) ([]mtop.OffShelfItem, bool, string, error) {
	c.offReads++
	return []mtop.OffShelfItem{{ID: "item-1", Title: "平台标题", Price: "1.00"}}, false, "", nil
}

// TestOffShelfRelistReceipt 验证明确成功和平台拒绝对本地展示的影响，以及整个操作只提交一次。
func TestOffShelfRelistReceipt(t *testing.T) {
	for _, refused := range []bool{false, true} {
		store, close := newAdapterTestStore(t)
		ctx := context.Background()
		row := db.ItemInfoRow{CookieID: "cid", ItemID: "item-1", ItemDescription: "原描述"}
		for _, err := range []error{store.Items.UpsertBasic(ctx, &row), store.Items.SetMultiQuantity(ctx, "cid", "item-1", true), store.Items.SetPlatformOffShelf(ctx, "cid", "item-1", true)} {
			if err != nil {
				t.Fatal(err)
			}
		}
		writes := 0
		c := &staleSellerLists{relistClientStub: relistClientStub{relist: func(_ context.Context, _ string, id string) (*mtop.ItemRelistResult, error) {
			writes++
			if refused {
				return nil, errors.New("平台拒绝")
			}
			return &mtop.ItemRelistResult{ItemID: id}, nil
		}}}
		p := NewItemPublishPort(store, func() mtop.Client { return c }, nil, nil, nil)
		err := p.RelistOffShelf(ctx, 1, "cid", "item-1")
		if (err != nil) != refused || writes != 1 || c.activeReads != 1 || c.offReads != 1 {
			t.Fatalf("refused=%t err=%v writes=%d reads=%d/%d", refused, err, writes, c.activeReads, c.offReads)
		}
		rows, err := store.Items.AllForCookie(ctx, "cid")
		if err != nil || (refused && len(rows) != 0) || (!refused && (len(rows) != 1 || !rows[0].MultiQuantityDelivery || rows[0].ItemDescription != "原描述")) {
			t.Fatalf("refused=%t rows=%v err=%v", refused, rows, err)
		}
		close()
	}
}
