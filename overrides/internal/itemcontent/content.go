// Package itemcontent 定义卖家商品编辑页与闲鱼编辑详情共享的文案和价格字段。
package itemcontent

import (
	"encoding/json"
	"errors"
	"fmt"
	"strings"

	"xianyu-go/internal/money"
)

// Fields 是用户看到或准备提交的商品字段。
type Fields struct {
	Title       string `json:"title"`
	Description string `json:"description"`
	Price       string `json:"price"`
}

// Category 保存闲鱼推荐的完整类目标识，用于卖家编辑和回读核对。
type Category struct {
	CatID        string `json:"cat_id"`
	CatName      string `json:"cat_name"`
	ChannelCatID string `json:"channel_cat_id,omitempty"`
	TBCatID      string `json:"tb_cat_id,omitempty"`
}

// CategoryChange 只在用户明确选择新类目时提交并校验原类目。
type CategoryChange struct {
	ExpectedID        string   `json:"expected_id"`
	ExpectedChannelID string   `json:"expected_channel_id,omitempty"`
	Target            Category `json:"target"`
}

// Snapshot 是当前在售商品的线上编辑视图。
type Snapshot struct {
	Fields
	Category   string `json:"category"`
	CategoryID string `json:"category_id"`
	// ChannelID 区分同一基础类目下的不同闲鱼频道类目。
	ChannelID string `json:"channel_cat_id,omitempty"`
	// CategoryRevision 标识生成推荐时所用的商品快照。
	CategoryRevision string `json:"category_revision,omitempty"`
	// CategoryOptions 是当前商品在卖家编辑器中可直接选择的类目。
	CategoryOptions []Category `json:"category_options,omitempty"`
	// CategoryUnavailable 只表示类目列表读取失败，其余字段仍然可以编辑。
	CategoryUnavailable bool `json:"category_unavailable,omitempty"`
	MultiSpec           bool `json:"multi_spec"`
}

// Update 将用户打开编辑器时的字段与待保存的新字段一起提交。
type Update struct {
	Expected       Fields          `json:"expected"`
	Desired        Fields          `json:"desired"`
	CategoryChange *CategoryChange `json:"category_change,omitempty"`
}

// UnmarshalJSON 区分主动清空描述与调用方漏传字段。
func (u *Update) UnmarshalJSON(raw []byte) error {
	type wireFields struct {
		Title       *string `json:"title"`
		Description *string `json:"description"`
		Price       *string `json:"price"`
	}
	var body struct {
		Expected, Desired wireFields
		CategoryChange    *CategoryChange `json:"category_change"`
	}
	if err := json.Unmarshal(raw, &body); err != nil {
		return err
	}
	for _, f := range []wireFields{body.Expected, body.Desired} {
		if f.Title == nil || f.Description == nil || f.Price == nil {
			return ErrInvalid
		}
	}
	u.Expected = Fields{*body.Expected.Title, *body.Expected.Description, *body.Expected.Price}
	u.CategoryChange = body.CategoryChange
	u.Desired = Fields{*body.Desired.Title, *body.Desired.Description, *body.Desired.Price}
	return nil
}

// ErrChanged 表示打开弹窗以后平台字段已经改变。
var ErrChanged = errors.New("闲鱼上的商品资料已变化，请重新读取后编辑")

// ErrInvalid 表示当前字段值或规格价格不允许这样修改。
var ErrInvalid = errors.New("请填写商品标题和有效价格，多规格商品须保留各规格的价格")

// ErrCategoryInvalid 表示未提供可提交的新类目标识。
var ErrCategoryInvalid = errors.New("请选择闲鱼返回的有效类目")

// ErrUnverified 表示平台已接受编辑，但回读仍未确认三个字段一致。
var ErrUnverified = errors.New("闲鱼已接收修改，重新读取后可核对最新商品资料")

// ErrCatalog 表示已核对线上结果，但本地缓存写入失败。
var ErrCatalog = errors.New("闲鱼已保存，Ydisks 商品列表更新失败，请同步商品列表")

// Normalize 校验标题和价格，把金额规范为两位小数供平台回读比较。
func (f Fields) Normalize() (Fields, error) {
	cents, err := money.ParseYuanToCents(f.Price)
	f.Title = strings.TrimSpace(f.Title)
	if err != nil || cents < 0 || f.Title == "" {
		return Fields{}, ErrInvalid
	}
	f.Price = PriceText(cents)
	return f, nil
}

// PriceText 把平台整数分转换为精确的元文本。
func PriceText(cents int64) string { return fmt.Sprintf("%d.%02d", cents/100, cents%100) }
