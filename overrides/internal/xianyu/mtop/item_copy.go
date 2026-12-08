package mtop

import (
	"context"
	"errors"
	"net/url"
	"strconv"
	"strings"
	"time"
)

// ItemCopyFields 包含从已登录卖家编辑详情读取的商品发布字段。
type ItemCopyFields struct {
	// Title、Description 分别是标题和去除平台内嵌标题后的描述。
	Title, Description string
	// PriceCents 是当前售价（分）。
	PriceCents int64
	// Images 是按平台原顺序排列的图片地址。
	Images []string
	// Category 是编辑详情所在的类目。
	Category PublishCategory
	// Quantity 是当前库存。
	Quantity int
}

// CopyFields 从在售的单规格商品读取安全的发布字段。
func (detail *ItemEditDetail) CopyFields(itemID string) (ItemCopyFields, error) {
	if detail == nil || detail.ItemID != itemID {
		return ItemCopyFields{}, ErrItemEditDetailUnusable
	}
	if strings.TrimSpace(detail.Status) != itemStatusOnSale || detail.MultiSpec {
		return ItemCopyFields{}, errors.New("仅支持同步在售的单规格商品")
	}
	// itemText、itemPrice 和 itemCategory 是平台返回的商品字段。

	itemPrice := mapFromAny(detail.raw["itemPriceDTO"])
	itemCategory := mapFromAny(detail.raw["itemCatDTO"])
	// title、desc 是编辑详情中的原始商品文案。
	title, desc, textErr := sellerItemText(detail.raw)
	if textErr != nil {
		return ItemCopyFields{}, textErr
	}
	// price 是平台售价（单位为分）。
	price, priceErr := strconv.ParseInt(mtopString(itemPrice["priceInCent"]), 10, 64)
	// rawImages 是平台返回的图片对象列表。
	rawImages, _ := detail.raw["imageInfoDOList"].([]any)
	// images 保留全部图片及其排列顺序。
	images := make([]string, 0, len(rawImages))
	// row 是待解析的图片对象。
	for _, row := range rawImages {
		// imageURL 是原图地址。
		imageURL := mtopString(mapFromAny(row)["url"])
		if strings.HasPrefix(imageURL, "//") {
			imageURL = "https:" + imageURL
		}
		// parsed、parseErr 用于校验图片地址，并统一闲鱼返回的旧版 HTTP 地址。
		parsed, parseErr := url.Parse(imageURL)
		if parseErr != nil || parsed.Hostname() == "" || parsed.User != nil ||
			(parsed.Scheme != "https" && parsed.Scheme != "http") {
			return ItemCopyFields{}, ErrItemEditDetailUnusable
		}
		parsed.Scheme = "https"
		images = append(images, parsed.String())
	}
	if priceErr != nil || price <= 0 || len(images) == 0 {
		return ItemCopyFields{}, ErrItemEditDetailUnusable
	}
	return ItemCopyFields{Title: title, Description: desc, PriceCents: price, Images: images,
		Category: publishCategoryFromMap(itemCategory), Quantity: detail.Quantity}, nil
}

// ReplaceItemContent 更新目标商品的发布内容，保留目标商品库存和在售状态。
func (c *ClientImpl) ReplaceItemContent(ctx context.Context, cookies, itemID string, request PublishItemRequest) (*PublishItemResult, error) {
	// detail、err 是目标账号的线上编辑快照。
	detail, err := c.FetchItemEditDetail(ctx, cookies, itemID)
	if err != nil {
		return nil, err
	}
	if detail.ItemID != itemID || detail.MultiSpec || strings.TrimSpace(detail.Status) != itemStatusOnSale {
		return nil, errors.New("请选择目标账号中仍在售的单规格商品")
	}
	// payload、err 是保留目标经营字段的完整编辑载荷。
	payload, err := cloneItemEditPayload(detail, itemID)
	if err != nil {
		return nil, err
	}
	// price 保存目标价格结构，原价等配置沿用目标。
	price := mapFromAny(payload["itemPriceDTO"])
	if price == nil || request.PriceCents <= 0 || request.Title == "" || len(request.Images) == 0 {
		return nil, ErrItemEditDetailUnusable
	}
	price["priceInCent"] = strconv.FormatInt(request.PriceCents, 10)
	payload["itemTextDTO"] = map[string]any{
		"title": request.Title, "desc": request.Description, "titleDescSeparate": true,
		"wlDescription": request.Title + request.Description,
	}
	if request.PreferredCategory != nil {
		// category 是待同步的源商品类目。
		category := request.PreferredCategory
		payload["itemCatDTO"] = map[string]any{"catId": category.CatID, "catName": category.CatName,
			"channelCatId": category.ChannelCatID, "tbCatId": category.TBCatID}
	}
	if detail.UpdatedCookies != "" {
		cookies = detail.UpdatedCookies
	}
	// photos 保存用目标账号上传后的商品图。
	photos := make([]map[string]any, 0, len(request.Images))
	// cover 是首张上传成功的商品图。
	cover := ""
	// index 和 image 分别是图片顺序与当前待上传图片。
	for index, image := range request.Images {
		// photo、updated、uploadErr 是上传结果、账号会话及错误。
		photo, updated, uploadErr := c.uploadPublishImage(ctx, cookies, image)
		if uploadErr != nil {
			return nil, uploadErr
		}
		if updated != "" {
			cookies = updated
		}
		if index == 0 {
			cover = photo.URL
		}
		photos = append(photos, publishImagePayload(photo, index == 0))
	}
	payload["imageInfoDOList"] = photos
	if request.BeforePublish != nil {
		if err := request.BeforePublish(ctx); err != nil {
			return nil, err
		}
	}
	// editCtx、cancel 限制最终编辑请求的执行时间。
	editCtx, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	// message、updated、err 是平台对原商品编辑的响应结果。
	message, _, updated, err := c.submitItemEdit(editCtx, cookies, &ItemEditDetail{}, itemID, payload)
	if err != nil {
		return nil, err
	}
	if updated == "" {
		updated = cookies
	}
	// 再从闲鱼卖家编辑详情确认标题和价格，不能仅凭提交返回成功更新本地目录。
	verified, readErr := c.FetchItemEditDetail(editCtx, updated, itemID)
	if readErr != nil {
		return nil, readErr
	}
	if verified.ItemID != itemID || mtopString(mapFromAny(verified.raw["itemTextDTO"])["title"]) != request.Title ||
		mtopString(mapFromAny(verified.raw["itemPriceDTO"])["priceInCent"]) != strconv.FormatInt(request.PriceCents, 10) {
		return nil, errors.New("闲鱼编辑已提交，但回读标题或价格尚未与源商品一致")
	}
	if verified.UpdatedCookies != "" {
		updated = verified.UpdatedCookies
	}
	// category 是本次提交的商品类目。
	category := publishCategoryFromMap(mapFromAny(payload["itemCatDTO"]))
	return &PublishItemResult{
		ItemID: itemID, ItemURL: "https://www.goofish.com/item?id=" + url.QueryEscape(itemID),
		Title: request.Title, PriceText: publishRepresentativePriceText(request),
		CategoryID: category.CatID, CategoryName: category.CatName, ImageURL: cover, Quantity: detail.Quantity,
		UpdatedCookies: updated, RawData: map[string]any{"message": message, "updated_existing": true},
	}, nil
}
