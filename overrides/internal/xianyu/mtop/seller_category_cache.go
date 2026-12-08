package mtop

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"sync"
	"time"

	"xianyu-go/internal/itemcontent"
	"xianyu-go/internal/xianyu/protocol"
)

// SellerEditorPlatform 提供卖家编辑详情和平台类目推荐。
type SellerEditorPlatform interface {
	FetchItemEditDetail(context.Context, string, string) (*ItemEditDetail, error)
	fetchPublishCategoryCard(context.Context, string, map[string]any) (map[string]any, string, error)
}

// SellerEditorScope 以 Ydisks 用户、账号和线上商品隔离缓存。
type SellerEditorScope struct {
	UserID        int64
	Account, Item string
}

// sellerCategoryKey 额外核对实际登录的闲鱼账号，避免账号重绑后误用旧数据。
type sellerCategoryKey struct {
	SellerEditorScope
	platformUser string
}

// sellerCategoryEntry 只保留推荐需要的快照和参数，绝不保存请求 Cookie。
type sellerCategoryEntry struct {
	detail  itemcontent.Snapshot
	params  []byte
	expires time.Time
	options []itemcontent.Category
	ready   bool
}

// SellerCategoryCache 限制为 64 件商品，按首次读到对应快照的时间保留 5 分钟。
type SellerCategoryCache struct {
	mu      sync.Mutex
	entries map[sellerCategoryKey]sellerCategoryEntry
}

// Invalidate 在提交编辑后移除该商品的旧快照，即使平台结果暂待核对。
func (c *SellerCategoryCache) Invalidate(scope SellerEditorScope, cookies string) {
	key := sellerCategoryKey{scope, protocol.TransCookies(cookies)["unb"]}
	c.mu.Lock()
	defer c.mu.Unlock()
	delete(c.entries, key)
}

func (c *SellerCategoryCache) lookup(key sellerCategoryKey, revision string) (sellerCategoryEntry, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	entry, ok := c.entries[key]
	return entry, ok && time.Now().Before(entry.expires) && entry.detail.CategoryRevision == revision
}

// remember 将新快照加入有容量限制的表。同一快照的再次读取不会延期。
func (c *SellerCategoryCache) remember(key sellerCategoryKey, entry sellerCategoryEntry) {
	c.mu.Lock()
	defer c.mu.Unlock()
	now := time.Now()
	old, exists := c.entries[key]
	if exists && old.detail.CategoryRevision == entry.detail.CategoryRevision && now.Before(old.expires) {
		return
	}
	if c.entries == nil {
		c.entries = make(map[sellerCategoryKey]sellerCategoryEntry)
	}
	if !exists && len(c.entries) >= 64 {
		var oldest sellerCategoryKey
		var expires time.Time
		for k, v := range c.entries {
			if expires.IsZero() || v.expires.Before(expires) {
				oldest, expires = k, v.expires
			}
		}
		delete(c.entries, oldest)
	}
	entry.expires = now.Add(5 * time.Minute)
	c.entries[key] = entry
}

// Read 打开弹窗时始终实时核对详情。只有带同一快照标识的类目请求才走缓存。
func (c *SellerCategoryCache) Read(ctx context.Context, platform SellerEditorPlatform, cookies string, scope SellerEditorScope, include bool, revision string) (itemcontent.Snapshot, string, error) {
	ctx = context.WithValue(ctx, editorReadPacingKey{}, true)
	key := sellerCategoryKey{scope, protocol.TransCookies(cookies)["unb"]}
	var entry sellerCategoryEntry
	var hit bool
	if include && revision != "" && key.platformUser != "" {
		entry, hit = c.lookup(key, revision)
	}
	var updated string
	if !hit {
		d, err := platform.FetchItemEditDetail(ctx, cookies, scope.Item)
		if err != nil {
			return itemcontent.Snapshot{}, "", err
		}
		if d == nil {
			return itemcontent.Snapshot{}, "", ErrItemEditDetailUnusable
		}
		updated = d.UpdatedCookies
		entry.detail, err = d.editableContent(scope.Item)
		if err != nil || entry.detail.CategoryID == "" {
			return entry.detail, updated, err
		}
		entry.params, err = json.Marshal(d.categoryParams(entry.detail))
		if err != nil {
			return entry.detail, updated, err
		}
		if key.platformUser != "" && len(entry.params)+len(entry.detail.Title)+len(entry.detail.Description) <= 96*1024 {
			// 指纹包括真实字段、图像和已选属性。相同商品换图也会产生新标识。
			h := sha256.New()
			_, _ = h.Write(entry.params)
			_ = json.NewEncoder(h).Encode(entry.detail)
			entry.detail.CategoryRevision = hex.EncodeToString(h.Sum(nil))
			c.remember(key, entry)
		}
	}
	if !include {
		return entry.detail, updated, nil
	}
	if hit && entry.ready {
		entry.detail.CategoryOptions = entry.options
		return entry.detail, updated, nil
	}
	if updated != "" {
		cookies = updated
	}
	// 每次调用从不可变参数创建独立请求，避免不同浏览器并发写入同一份数据。
	var params map[string]any
	if err := json.Unmarshal(entry.params, &params); err != nil {
		return entry.detail, updated, err
	}
	result, renewed, err := recommendEditorCategories(ctx, platform, cookies, params, entry.detail)
	if renewed != "" {
		updated = renewed
	}
	if err == nil && !result.CategoryUnavailable && result.CategoryRevision != "" {
		c.mu.Lock()
		// 已过期、已保存编辑或被新快照替换的旧请求不得恢复旧内容。
		if current, ok := c.entries[key]; ok && current.detail.CategoryRevision == result.CategoryRevision && time.Now().Before(current.expires) {
			current.options, current.ready = result.CategoryOptions, true
			c.entries[key] = current
		}
		c.mu.Unlock()
	}
	return result, updated, err
}
