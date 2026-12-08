package mtop

import (
	"context"
	"errors"
	"strconv"
	"strings"
	"time"

	"xianyu-go/internal/itemcontent"
	"xianyu-go/internal/money"
)

// editableContent 提取账号实际编辑详情中的文案和价格，拒绝用缺失描述充当空字符串。
func (d *ItemEditDetail) editableContent(id string) (itemcontent.Snapshot, error) {
	if d == nil || d.ItemID != id || d.Status != itemStatusOnSale {
		return itemcontent.Snapshot{}, ErrItemEditDetailUnusable
	}
	title, desc, err := sellerItemText(d.raw)
	if err != nil {
		return itemcontent.Snapshot{}, err
	}
	cents, err := strconv.ParseInt(mtopString(mapFromAny(d.raw["itemPriceDTO"])["priceInCent"]), 10, 64)
	if err != nil || cents < 0 {
		return itemcontent.Snapshot{}, ErrItemEditDetailUnusable
	}
	category := publishCategoryFromMap(mapFromAny(d.raw["itemCatDTO"]))
	return itemcontent.Snapshot{Fields: itemcontent.Fields{Title: title, Description: desc, Price: itemcontent.PriceText(cents)}, Category: category.CatName, CategoryID: category.CatID, ChannelID: category.ChannelCatID, MultiSpec: d.MultiSpec}, nil
}

// sellerItemText 去除旧版商品描述开头的平台内嵌标题，保留正文换行。
func sellerItemText(raw map[string]any) (string, string, error) {
	fields := mapFromAny(raw["itemTextDTO"])
	title := mtopString(fields["title"])
	desc, ok := fields["desc"].(string)
	if title == "" || !ok {
		return "", "", ErrItemEditDetailUnusable
	}
	if fields["titleDescSeparate"] == false || strings.EqualFold(mtopString(fields["titleDescSeparate"]), "false") {
		if after, found := strings.CutPrefix(desc, title); found {
			desc = strings.TrimPrefix(strings.TrimPrefix(after, "\r"), "\n")
		}
	}
	return title, desc, nil
}

// ReadItemContent 只读当前卖家编辑详情，不从本地目录补空字段。
func (c *ClientImpl) ReadItemContent(ctx context.Context, cookies, id string) (itemcontent.Snapshot, string, error) {
	d, err := c.FetchItemEditDetail(ctx, cookies, id)
	if err != nil {
		return itemcontent.Snapshot{}, "", err
	}
	s, err := d.editableContent(id)
	return s, d.UpdatedCookies, err
}

// categoryParams 提取推荐类目需要的商品文案、图片和已选属性。
func (detail *ItemEditDetail) categoryParams(result itemcontent.Snapshot) map[string]any {
	// params 沿用闲鱼卖家编辑器的文案、图片、当前类目和已选属性。
	body := mtopString(mapFromAny(detail.raw["itemTextDTO"])["desc"])
	if body == "" {
		body = result.Title
	}
	params := map[string]any{"title": body, "description": body, "scene": "newPublishChoice", "publishScene": "mainPublish", "multiSKU": false, "lockCpv": false, "catId": result.CategoryID, "catName": result.Category, "channelCatId": result.ChannelID, "currentCardList": []any{}}
	images, _ := detail.raw["imageInfoDOList"].([]any)
	if len(images) > 0 {
		params["imageInfos"] = images
	}
	selected, _ := detail.raw["itemLabelExtList"].([]any)
	if len(selected) > 0 {
		params["selectedList"] = selected
	}
	return params
}

// recommendEditorCategories 将分类卡合并到打开时的商品快照中。每次调用独占 params。
func recommendEditorCategories(ctx context.Context, platform SellerEditorPlatform, cookies string, params map[string]any, result itemcontent.Snapshot) (itemcontent.Snapshot, string, error) {
	// 分类接口延迟或失败时仍返回正文，页面提供单独重读类目的入口。
	categoryCtx, cancel := context.WithTimeout(ctx, 12*time.Second)
	defer cancel()
	params["uniqueCode"] = strconv.FormatInt(time.Now().UnixMicro(), 10)
	card, renewed, err := platform.fetchPublishCategoryCard(categoryCtx, cookies, params)
	if err != nil {
		result.CategoryUnavailable = true
		return result, renewed, nil
	}
	seen := map[string]bool{}
	for _, option := range categoryCandidatesFromCards(card) {
		if !seen[option.ChannelCatID] {
			result.CategoryOptions = append(result.CategoryOptions, itemcontent.Category(option))
			seen[option.ChannelCatID] = true
		}
	}
	return result, renewed, nil
}

// SaveItemContent 在最新详情上修改文案、类目和单规格价格，按卖家入口和明确业务回执选择提交方式。
func (c *ClientImpl) SaveItemContent(ctx context.Context, cookies, id string, u itemcontent.Update) (itemcontent.Snapshot, string, error) {
	d, err := c.FetchItemEditDetail(ctx, cookies, id)
	if err != nil {
		return itemcontent.Snapshot{}, "", err
	}
	s, err := d.editableContent(id)
	updated := d.UpdatedCookies
	if err != nil {
		return s, updated, err
	}
	next, err := u.Desired.Normalize()
	if err != nil || (s.MultiSpec && next.Price != s.Price) {
		return s, updated, itemcontent.ErrInvalid
	}
	// categoryID 是最终的预期类目，只在操作明确选中类目时改变。
	categoryID, channelID := s.CategoryID, s.ChannelID
	categoryChanged := false
	if u.CategoryChange != nil {
		cat := PublishCategory(u.CategoryChange.Target)
		if u.CategoryChange.ExpectedID == "" || !validPublishCategory(cat) {
			return s, updated, itemcontent.ErrCategoryInvalid
		}
		categoryChanged = cat.CatID != s.CategoryID || cat.ChannelCatID != s.ChannelID
		if categoryChanged && (u.CategoryChange.ExpectedID != s.CategoryID || (u.CategoryChange.ExpectedChannelID != "" && u.CategoryChange.ExpectedChannelID != s.ChannelID)) {
			return s, updated, itemcontent.ErrChanged
		}
		categoryID, channelID = cat.CatID, cat.ChannelCatID
	}
	if next == s.Fields && !categoryChanged {
		return s, updated, nil
	}
	if s.Fields != u.Expected {
		return s, updated, itemcontent.ErrChanged
	}
	cents, _ := money.ParseYuanToCents(next.Price)
	currentCents, _ := money.ParseYuanToCents(s.Price)
	if next.Price != s.Price && cents <= 0 {
		return s, updated, itemcontent.ErrInvalid
	}
	if !s.MultiSpec && cents < currentCents && next.Title == s.Title && next.Description == s.Description && !categoryChanged {
		// 纯降价使用卖家“我发布的”降价入口，amount 是最终售价的整数分。
		if updated != "" {
			cookies = updated
		}
		const api = "mtop.taobao.idle.fast.markdown"
		data, newCookies, callErr := c.accountTaskRequest(ctx, cookies, "https://h5api.m.goofish.com/h5/mtop.taobao.idle.fast.markdown/1.0/", api, "1.0", map[string]any{"itemId": id, "amount": cents, "params": nil}, "https://h5.m.goofish.com/wow/moyu/moyu-project/idle-my-publish/pages/mainsecond")
		if newCookies != "" {
			updated = newCookies
		}
		if callErr != nil {
			return s, updated, callErr
		}
		if data == nil || data.Data["result"] != true {
			return s, updated, errors.New("闲鱼未确认本次降价")
		}
	} else {
		payload, buildErr := cloneItemEditPayload(d, id)
		if buildErr != nil {
			return s, updated, buildErr
		}
		if next.Title != s.Title || next.Description != s.Description {
			if textErr := updateSellerText(mapFromAny(payload["itemTextDTO"]), s.Fields, next); textErr != nil {
				return s, updated, textErr
			}
		}
		if next.Price != s.Price {
			mapFromAny(payload["itemPriceDTO"])["priceInCent"] = strconv.FormatInt(cents, 10)
		}
		if categoryChanged {
			cat := u.CategoryChange.Target
			payload["itemCatDTO"] = map[string]any{"catId": cat.CatID, "catName": cat.CatName, "channelCatId": cat.ChannelCatID, "tbCatId": cat.TBCatID}
		}
		_, _, updated, err = c.submitItemEdit(ctx, cookies, d, id, payload)
		if errors.Is(err, ErrItemEditUnsupported) || leadEditRequired(err) {
			// 仅在平台明确拒绝 PC 编辑链路时进入同一卖家的通用编辑器。未知结果、校验失败和账号验证都不重发。
			if updated != "" {
				cookies = updated
			}
			payload["sourceId"] = "pcMainPublish"
			const api = "mtop.idle.idleitem.edit"
			_, _, renewed, leadErr := c.submitSellerEdit(ctx, cookies, &ItemEditDetail{}, payload, api, "https://h5api.m.goofish.com/h5/mtop.idle.idleitem.edit/1.0/")
			if renewed != "" {
				updated = renewed
			}
			err = leadErr
		}
		if err != nil {
			return s, updated, err
		}
	}
	if updated != "" {
		cookies = updated
	}
	// 编辑回执之后只读核对，允许平台详情短暂滞后。
	for attempt := 0; attempt < 3; attempt++ {
		if attempt > 0 {
			select {
			case <-ctx.Done():
				return s, updated, itemcontent.ErrUnverified
			case <-time.After(time.Duration(attempt) * time.Second):
			}
		}
		verified, renewed, readErr := c.ReadItemContent(ctx, cookies, id)
		if renewed != "" {
			updated, cookies = renewed, renewed
		}
		if readErr == nil && verified.Fields == next && verified.CategoryID == categoryID && (u.CategoryChange == nil || verified.ChannelID == channelID) {
			return verified, updated, nil
		}
	}
	return s, updated, itemcontent.ErrUnverified
}

// leadEditRequired 只识别服务类商品明确指定卖家编辑器的业务码。
func leadEditRequired(err error) bool {
	var res *MTopResponseError
	if !errors.As(err, &res) || res.API != "mtop.idle.pc.idleitem.edit" || res.Kind != MTopErrorBusiness {
		return false
	}
	for _, ret := range res.Ret {
		code, _, _ := strings.Cut(ret, "::")
		if code == "FAIL_BIZ_LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH" {
			return true
		}
	}
	return false
}
