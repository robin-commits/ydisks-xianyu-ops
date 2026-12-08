package adapter

import (
	"context"
	"errors"
	"time"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/db"
	"xianyu-go/internal/xianyu/mtop"
)

// locateSellerItem 按平台 ID 检查卖家在售和下架列表，读取不完整时禁止据此新增。
func locateSellerItem(ctx context.Context, client mtop.Client, cookies, itemID string) (string, *mtop.ItemListItem, string, error) {
	active, err := client.FetchAllItems(ctx, cookies, 20, 20)
	if err != nil {
		return "", nil, "", err
	}
	if active == nil {
		return "", nil, "", errors.New("闲鱼未返回卖家商品目录")
	}
	updated := active.UpdatedCookies
	if updated != "" {
		cookies = updated
	}
	for _, r := range active.Items {
		if r.ID == itemID {
			if r.ItemStatus != 0 {
				return "unavailable", nil, updated, nil
			}
			return "active", &r, updated, nil
		}
	}
	reader, ok := client.(interface {
		FetchOffShelfItems(context.Context, string, int) ([]mtop.OffShelfItem, bool, string, error)
	})
	if !ok {
		return "", nil, updated, itemapp.ErrDownShelfUnsupported
	}
	for page := 1; page <= 20; page++ {
		rows, more, next, err := reader.FetchOffShelfItems(ctx, cookies, page)
		if next != "" {
			updated, cookies = next, next
		}
		if err != nil {
			return "", nil, updated, err
		}
		for _, r := range rows {
			if r.ID == itemID {
				return "off_shelf", &mtop.ItemListItem{ID: r.ID, Title: r.Title, PriceText: r.Price}, updated, nil
			}
		}
		if !more {
			return "absent", nil, updated, nil
		}
	}
	return "", nil, updated, errors.New("下架列表未读取完整")
}

// sellerListing 使用对应账号的会话核实当前商品所在目录。
func (p *ItemPublishPort) sellerListing(ctx context.Context, userID int64, account, item string) (string, *mtop.ItemListItem, error) {
	var state string
	var listing *mtop.ItemListItem
	persistErr, callErr := p.runItemEditCall(ctx, userID, account, 45*time.Second, itemapp.ErrDownShelfCredentialChanged,
		func(ctx context.Context, c mtop.Client, cookie string) (string, error) {
			var updated string
			var err error
			state, listing, updated, err = locateSellerItem(ctx, c, cookie, item)
			return updated, err
		}, mapStockError)
	return state, listing, errors.Join(callErr, persistErr)
}

// SellerItemState 用于每次跨账号预检验证已有发布历史是否仍指向在售商品。
func (p *ItemPublishPort) SellerItemState(ctx context.Context, userID int64, account, item string) (string, error) {
	state, _, err := p.sellerListing(ctx, userID, account, item)
	return state, err
}

// RelistOffShelf 在确认卖家当前商品状态后执行一次上架，并只更新选中的本地商品。
func (p *ItemPublishPort) RelistOffShelf(ctx context.Context, userID int64, account, item string) error {
	state, listing, err := p.sellerListing(ctx, userID, account, item)
	if err != nil {
		return err
	}
	if listing == nil || (state != "active" && state != "off_shelf") {
		return itemapp.ErrDeleteRequiresOffShelf
	}
	// 下架目录短时间滞后时，以卖家编辑详情已在售或上架接口的明确成功回执为准。
	if state == "off_shelf" {
		if _, err = p.RelistItem(ctx, userID, account, item); err != nil {
			return err
		}
	}
	// 缓存目录慢于编辑接口。只恢复已确认商品的本地记录，保留原规格、库存设置和规则。
	saveCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	if err = p.store.Items.RestoreRelistedItem(saveCtx, db.ItemInfoRow{CookieID: account, ItemID: item, ItemTitle: listing.Title, ItemPrice: listing.PriceText, ItemCategory: listing.CategoryID, ItemDetail: listing.ItemDetail}); err != nil {
		return errors.Join(itemapp.ErrShelfCatalogWrite, err)
	}
	return nil
}
