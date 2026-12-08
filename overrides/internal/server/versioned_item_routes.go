package server

import (
	"github.com/go-chi/chi/v5"

	"xianyu-go/internal/auth"
)

// mountVersionedItems 挂载商品列表、详情、发布、更新和删除的 `/api/v1` 兼容入口。
func (s *Server) mountVersionedItems(r chi.Router) {
	r.Group(func(r chi.Router) {
		r.Use(s.Auth.Middleware)
		r.Use(auth.RequireAuth)
		r.With(auth.RequireSession).Get("/api/v1/selection", s.selection)
		r.With(auth.RequireSession).Post("/api/v1/selection", s.selection)
		r.Get("/api/v1/items", s.listItems)
		r.Get("/api/v1/items/cookie/{cookie_id}", s.listItemsByCookie)
		r.Get("/api/v1/items/{cookie_id}/{item_id}", s.getItem)
		r.Get("/api/v1/items/cookie/{cookie_id}/off-shelf", s.listOffShelfItems)
		r.Post("/api/v1/items/{cookie_id}/{item_id}/unpublish", s.unpublishItem)
		r.Post("/api/v1/items/{cookie_id}/{item_id}/relist", s.relistOffShelfItem)
		r.Delete("/api/v1/items/{cookie_id}/{item_id}/platform", s.deleteOffShelfItem)
		r.Post("/api/v1/items/{cookie_id}/{item_id}/copy-preview", s.previewItemCopy)
		r.Get("/api/v1/items/{cookie_id}/{item_id}/content", s.sellerItemContent)
		r.Put("/api/v1/items/{cookie_id}/{item_id}/content", s.sellerItemContent)
		r.Get("/api/v1/items/{cookie_id}/{item_id}/stock", s.getItemStock)
		r.Put("/api/v1/items/{cookie_id}/{item_id}/stock", s.updateItemStock)
		r.Get("/api/v1/items/{cookie_id}/{item_id}/ai-settings", s.getItemAISettings)
		r.Post("/api/v1/items/{cookie_id}", s.createItem)
		r.Post("/api/v1/items/publish", s.publishItem)
		r.Put("/api/v1/items/{cookie_id}/{item_id}", s.updateItem)
		r.Put("/api/v1/items/{cookie_id}/{item_id}/ai-settings", s.updateItemAISettings)
		r.Delete("/api/v1/items/{cookie_id}/{item_id}", s.deleteItem)
		r.Put("/api/v1/items/{cookie_id}/{item_id}/multi-spec", s.setItemMultiSpec)
		r.Put("/api/v1/items/{cookie_id}/{item_id}/multi-quantity-delivery", s.setItemMultiQuantity)
	})
}
