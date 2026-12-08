package adapter

import (
	"context"
	"errors"
	"time"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/xianyu/mtop"
)

// DeleteOffShelf 使用目标账号会话确认商品状态并提交平台删除。
func (p *ItemPublishPort) DeleteOffShelf(ctx context.Context, userID int64, cookieID, itemID string) (bool, error) {
	// persistErr、callErr 分别是平台执行后的凭证写回错误与平台请求错误。
	persistErr, callErr := p.runItemEditCall(ctx, userID, cookieID, time.Minute, itemapp.ErrDownShelfCredentialChanged,
		func(callCtx context.Context, client mtop.Client, cookies string) (string, error) {
			// deleter、ok 判断当前客户端是否提供卖家删除能力。
			deleter, ok := client.(interface {
				DeleteOffShelfItem(context.Context, string, string) (string, error)
			})
			if !ok {
				return "", itemapp.ErrDownShelfUnsupported
			}
			return deleter.DeleteOffShelfItem(callCtx, cookies, itemID)
		}, func(err error) error {
			if errors.Is(err, mtop.ErrItemDeleteRequiresOffShelf) {
				return itemapp.ErrDeleteRequiresOffShelf
			}
			return err
		})
	if callErr != nil {
		return false, callErr
	}
	return true, persistErr
}

// ListOffShelf 在已保存卖家会话上读取当前一页下架商品。
func (p *ItemPublishPort) ListOffShelf(ctx context.Context, userID int64, cookieID string, page int) (itemapp.OffShelfPage, error) {
	// result 是当前页响应。
	result := itemapp.OffShelfPage{Items: []itemapp.OffShelfItem{}}
	// persistErr、callErr 分别表示账号会话写回及平台查询失败。
	persistErr, callErr := p.runItemEditCall(ctx, userID, cookieID, 30*time.Second, itemapp.ErrDownShelfCredentialChanged,
		func(callCtx context.Context, client mtop.Client, cookies string) (string, error) {
			// reader、ok 是闲鱼已下架列表读取能力。
			reader, ok := client.(interface {
				FetchOffShelfItems(context.Context, string, int) ([]mtop.OffShelfItem, bool, string, error)
			})
			if !ok {
				return "", itemapp.ErrDownShelfUnsupported
			}
			// rows、next、updated、err 是闲鱼列表、翻页标志、更新会话和查询错误。
			rows, next, updated, err := reader.FetchOffShelfItems(callCtx, cookies, page)
			if err != nil {
				return "", err
			}
			// row 是当前待转换的商品。
			for _, row := range rows {
				result.Items = append(result.Items, itemapp.OffShelfItem(row))
			}
			result.HasMore = next
			return updated, nil
		}, mapStockError)
	return result, errors.Join(persistErr, callErr)
}
