package mtop

import (
	"context"
	"errors"
	"strings"
)

// OffShelfItem 是闲鱼卖家已下架列表展示所需的字段。
type OffShelfItem struct {
	ID, Title, Price, Image, Reason string
}

// FetchOffShelfItems 按页读取卖家已下架商品，每次读取一页，沿用账号节流和签名续期。
func (c *ClientImpl) FetchOffShelfItems(ctx context.Context, cookies string, page int) ([]OffShelfItem, bool, string, error) {
	// api、endpoint 是闲鱼「我发布的」已下架分页接口。
	const api = "mtop.taobao.idle.user.pulloff.items"
	const endpoint = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.user.pulloff.items/4.0/"
	// result、updated、err 是平台响应、更新后的会话和读取错误。
	result, updated, err := c.accountTaskRequest(ctx, cookies, endpoint, api, "4.0",
		map[string]any{"rowsPerPage": 20, "pageNumber": page, "auctionTypes": []string{"a", "b", "d"}},
		"https://h5.m.goofish.com/wow/moyu/moyu-project/idle-my-publish/pages/mainsecond")
	if err != nil {
		return nil, false, updated, err
	}
	if result.Data == nil {
		return nil, false, updated, errors.New("闲鱼未返回已下架商品列表")
	}
	// cards 是平台返回的商品卡片和提示卡片。
	cards, ok := result.Data["cardList"].([]any)
	if raw := result.Data["cardList"]; raw != nil && !ok {
		return nil, false, updated, errors.New("闲鱼已下架商品列表格式无效")
	}
	// items 仅保留已下架商品卡片。
	items := make([]OffShelfItem, 0, len(cards))
	// raw 是当前列表卡片。
	for _, raw := range cards {
		// card 和 item 分别是卡片外层及商品内容。
		card := mapFromAny(raw)
		if mtopInt(card["cardType"]) != 4001 {
			continue
		}
		item := mapFromAny(card["cardData"])
		// id 是平台商品 ID，可用于后续删除。
		id := mtopString(item["id"])
		if id == "" {
			continue
		}
		// image 是平台给出的封面。
		image := mtopString(item["picUrl"])
		if strings.HasPrefix(image, "//") {
			image = "https:" + image
		}
		image = strings.Replace(image, "http://", "https://", 1)
		items = append(items, OffShelfItem{ID: id, Title: mtopString(item["title"]), Price: mtopString(item["priceDesc"]),
			Image: image, Reason: mtopString(item["headTitle"])})
	}
	// next 是平台的下一页标志。
	next, _ := boolLike(result.Data["nextPage"]).(bool)
	return items, next, updated, nil
}
