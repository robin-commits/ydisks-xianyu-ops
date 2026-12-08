package adapter

import (
	"context"
	"errors"
	"time"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/db"
	"xianyu-go/internal/itemcontent"
	"xianyu-go/internal/xianyu/mtop"
)

// ItemContent 复用卖家账号的凭证校验，只有回读核对成功才更新目录。
func (p *ItemPublishPort) ItemContent(ctx context.Context, user int64, account, id string, includeCategories bool, revision string, u *itemcontent.Update) (itemcontent.Snapshot, error) {
	var s itemcontent.Snapshot
	persistErr, err := p.runItemEditCall(ctx, user, account, 110*time.Second, itemapp.ErrStockCredentialChanged, func(ctx context.Context, c mtop.Client, cookies string) (string, error) {
		editor, ok := c.(interface {
			mtop.SellerEditorPlatform
			SaveItemContent(context.Context, string, string, itemcontent.Update) (itemcontent.Snapshot, string, error)
		})
		if !ok {
			return "", itemapp.ErrStockUnsupported
		}
		scope := mtop.SellerEditorScope{UserID: user, Account: account, Item: id}
		var updated string
		var err error
		if u == nil {
			s, updated, err = p.categories.Read(ctx, editor, cookies, scope, includeCategories, revision)
		} else {
			defer p.categories.Invalidate(scope, cookies)
			s, updated, err = editor.SaveItemContent(ctx, cookies, id, *u)
		}
		return updated, err
	}, mapStockError)
	if err != nil {
		return itemcontent.Snapshot{}, err
	}
	if persistErr != nil {
		p.logger.WarnContext(ctx, "商品编辑后保存账号会话失败", "account", account, "error", persistErr)
	}
	if u != nil {
		cacheCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer cancel()
		patch := db.ItemPatch{ItemTitle: &s.Title, ItemDescription: &s.Description, ItemPrice: &s.Price}
		if u.CategoryChange != nil {
			patch.ItemCategory = &s.CategoryID
		}
		if err = p.store.Items.Patch(cacheCtx, account, id, patch); err != nil {
			return s, errors.Join(itemcontent.ErrCatalog, err)
		}
	}
	return s, nil
}
