package items

import (
	"context"
	"xianyu-go/internal/itemcontent"
)

// ContentPort 提供当前账号在售商品的真实读取和编辑。
type ContentPort interface {
	ItemContent(context.Context, int64, string, string, bool, string, *itemcontent.Update) (itemcontent.Snapshot, error)
}

// ItemContent 读取卖家商品详情或提交经过并发校验的更新。
func (s *ItemStockService) ItemContent(ctx context.Context, user int64, account, id string, includeCategories bool, revision string, u *itemcontent.Update) (itemcontent.Snapshot, error) {
	p, ok := s.port.(ContentPort)
	if !ok {
		return itemcontent.Snapshot{}, ErrStockUnsupported
	}
	return p.ItemContent(ctx, user, account, id, includeCategories, revision, u)
}
