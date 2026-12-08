package adapter

import (
	"context"
	"time"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/xianyu/mtop"
)

// GetCopySource 复用商品库存读取所用的卖家会话来读取线上商品资料。
func (p *ItemPublishPort) GetCopySource(ctx context.Context, userID int64, cookieID, itemID string) (itemapp.CopySource, error) {
	// source 是用于发布预检的非敏感商品快照。
	var source itemapp.CopySource
	// persistErr 和 callErr 分别是凭证写回和平台读取错误。
	persistErr, callErr := p.runStockCall(ctx, userID, cookieID, 30*time.Second, func(callCtx context.Context, client mtop.ItemStockClient, cookies string) (string, error) {
		// detail、err 是源账号的线上编辑详情及读取错误。
		detail, err := client.FetchItemEditDetail(callCtx, cookies, itemID)
		if err != nil {
			return "", err
		}
		// fields、err 是经过商品标识和状态验证的发布字段。
		fields, err := detail.CopyFields(itemID)
		if err != nil {
			return "", err
		}
		source = itemapp.CopySource{Title: fields.Title, Description: fields.Description, PriceCents: fields.PriceCents, Images: fields.Images, Quantity: fields.Quantity,
			Category: itemapp.BatchPreviewCategory{CatID: fields.Category.CatID, CatName: fields.Category.CatName, ChannelCatID: fields.Category.ChannelCatID, TBCatID: fields.Category.TBCatID}}
		return detail.UpdatedCookies, nil
	})
	if callErr != nil {
		return itemapp.CopySource{}, callErr
	}
	if persistErr != nil {
		p.logger.WarnContext(ctx, "读取同步商品资料后保存账号会话失败", "account", cookieID, "error", persistErr)
	}
	return source, nil
}
