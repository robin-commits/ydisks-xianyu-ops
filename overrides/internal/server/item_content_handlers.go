package server

import (
	"errors"
	"net/http"
	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/itemcontent"
)

// sellerItemContent 从所属账号读取线上字段，或核对本次修改后再返回成功。
func (s *Server) sellerItemContent(w http.ResponseWriter, r *http.Request) {
	account, id, user, ok := s.itemStockIdentity(w, r)
	if !ok {
		return
	}
	port, ok := s.itemStockApplication().(itemapp.ContentPort)
	if !ok {
		writeErr(w, http.StatusNotImplemented, "当前版本缺少商品编辑服务")
		return
	}
	var update *itemcontent.Update
	if r.Method == http.MethodPut {
		update = &itemcontent.Update{}
		if err := decodeJSON(r, update); err != nil || update.Expected.Title == "" || update.Desired.Title == "" {
			writeErr(w, http.StatusBadRequest, "请提交原商品资料和待保存的字段")
			return
		}
	}
	// includeCategories 默认兼容完整编辑视图，弹窗首次读取可以只取线上详情。
	includeCategories := true
	if r.Method == http.MethodGet && r.URL.Query().Has("include_categories") {
		switch r.URL.Query().Get("include_categories") {
		case "true":
		case "false":
			includeCategories = false
		default:
			writeErr(w, http.StatusBadRequest, "include_categories 仅接受 true 或 false")
			return
		}
	}
	result, err := port.ItemContent(r.Context(), user, account, id, includeCategories, r.URL.Query().Get("category_revision"), update)
	setNoStore(w)
	switch {
	case err == nil:
		writeJSON(w, http.StatusOK, result)
	case errors.Is(err, itemcontent.ErrChanged):
		writeErrCode(w, http.StatusConflict, "item_content_changed", itemcontent.ErrChanged.Error(), "")
	case errors.Is(err, itemcontent.ErrCategoryInvalid):
		writeErr(w, http.StatusBadRequest, itemcontent.ErrCategoryInvalid.Error())
	case errors.Is(err, itemcontent.ErrInvalid):
		writeErr(w, http.StatusBadRequest, itemcontent.ErrInvalid.Error())
	case errors.Is(err, itemcontent.ErrUnverified):
		writeErrCode(w, http.StatusConflict, "item_edit_unverified", itemcontent.ErrUnverified.Error(), "")
	case errors.Is(err, itemcontent.ErrCatalog):
		writeErrCode(w, http.StatusBadGateway, "catalog_refresh_failed", itemcontent.ErrCatalog.Error(), "")
	case errors.Is(err, itemapp.ErrStockEditUnsupported):
		writeErr(w, http.StatusUnprocessableEntity, "闲鱼未开放这件商品的在线编辑。请在闲鱼 App 的“我发布的”中编辑这件商品")
	case errors.Is(err, itemapp.ErrStockCredentialChanged), errors.Is(err, itemapp.ErrStockRiskVerification), errors.Is(err, itemapp.ErrStockSessionExpired):
		writeItemStockError(w, r, err)
	default:
		writeInternalErr(w, r, http.StatusBadGateway, "闲鱼未确认商品资料，请重新读取核对", err)
	}
}
