package server

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/go-chi/chi/v5"

	itemapp "xianyu-go/internal/application/items"
)

// itemPlatformLifecycleData 是商品平台下架操作的非敏感结果字段。
type itemPlatformLifecycleData struct {
	// ItemID 是本次操作的闲鱼商品标识。
	ItemID string `json:"item_id"`
	// Status 是平台确认后的商品状态。
	Status string `json:"status"`
	// Message 是平台返回的安全摘要。
	Message string `json:"message"`
	// CookiePersisted 表示响应中的账号会话变化已可靠写回本地。
	CookiePersisted bool `json:"cookie_persisted"`
}

// itemPlatformLifecycleResponse 是商品平台下架成功响应。
type itemPlatformLifecycleResponse struct {
	// Success 表示平台已确认下架且本地会话写回完成。
	Success bool `json:"success"`
	// Data 是本次下架的非敏感结果。
	Data itemPlatformLifecycleData `json:"data"`
}

// unpublishItem 在闲鱼平台下架当前用户拥有的商品，不删除平台商品或本地商品记录。
func (s *Server) unpublishItem(w http.ResponseWriter, r *http.Request) {
	// cookieID、itemID 是路由中指定的账号和商品标识。
	cookieID := strings.TrimSpace(chi.URLParam(r, "cookie_id"))
	// itemID 是本次请求要在闲鱼平台下架的商品标识。
	itemID := strings.TrimSpace(chi.URLParam(r, "item_id"))
	if cookieID == "" || itemID == "" {
		writeErr(w, http.StatusBadRequest, "账号 ID 和商品 ID 不能为空")
		return
	}
	// ok 只读取账号归属元数据，不提前解密 Cookie；平台端口稍后在凭证锁内读取一次快照。
	if !s.requireCookieOwnership(w, r, cookieID) {
		return
	}
	// session 是已认证用户的非敏感身份；应用端口会再次按该用户校验账号凭证归属。
	session := authSess(r)
	if session == nil {
		writeErr(w, http.StatusUnauthorized, "未授权访问")
		return
	}
	// userID 是当前登录用户或外部令牌所属用户的主键。
	userID := session.UserID
	// outcome、err 保存平台下架结果和本地会话写回状态。
	outcome, err := s.itemPlatformLifecycleApplication().DownShelf(r.Context(), userID, cookieID, itemID)
	if err != nil {
		if errors.Is(err, itemapp.ErrShelfCatalogWrite) {
			writeErrCode(w, http.StatusBadGateway, "catalog_refresh_failed", itemapp.ErrShelfCatalogWrite.Error(), "")
			return
		}
		if outcome.PlatformSuccess {
			logInternalFailure(r.Context(), http.StatusBadGateway, err)
			setNoStore(w)
			writeErrDetails(w, http.StatusBadGateway, "platform_unpublished_cookie_persist_failed",
				"闲鱼平台已确认下架，但本地账号会话写回失败。请先刷新账号和商品状态，不要直接重复下架。", "",
				map[string]any{"item_id": itemID, "status": "off_sale", "platform_success": true, "cookie_persisted": false})
			return
		}
		switch {
		case errors.Is(err, itemapp.ErrDownShelfInvalidInput):
			writeErr(w, http.StatusBadRequest, "商品下架参数无效")
		case errors.Is(err, itemapp.ErrDownShelfCredentialChanged):
			writeErr(w, http.StatusConflict, "账号凭证已变化，请刷新账号后重试")
		case errors.Is(err, itemapp.ErrDownShelfUnsupported):
			writeErr(w, http.StatusNotImplemented, "当前平台客户端不支持商品下架")
		default:
			writeInternalErr(w, r, http.StatusBadGateway, "闲鱼平台未明确确认下架；请先刷新商品状态，确认仍在售后再重试", err)
		}
		return
	}
	if !outcome.PlatformSuccess || outcome.Status != "off_sale" || !outcome.CookiePersisted {
		writeErr(w, http.StatusBadGateway, "闲鱼平台未确认下架或账号会话未完成写回")
		return
	}
	setNoStore(w)
	writeJSON(w, http.StatusOK, itemPlatformLifecycleResponse{
		Success: true,
		Data:    itemPlatformLifecycleData{ItemID: outcome.ItemID, Status: outcome.Status, Message: outcome.Message, CookiePersisted: outcome.CookiePersisted},
	})
}

// deleteOffShelfItem 删除已下架的闲鱼商品，确认成功后清理本地记录。
func (s *Server) deleteOffShelfItem(w http.ResponseWriter, r *http.Request) {
	// cookieID、itemID、userID 是校验过归属的账号与商品标识。
	cookieID, itemID, userID, ok := s.itemStockIdentity(w, r)
	if !ok {
		return
	}
	// deleter、supported 是卖家删除应用端口。
	deleter, supported := s.itemPlatformLifecycleApplication().(itemapp.ItemPlatformDeletePort)
	if !supported {
		writeErr(w, http.StatusNotImplemented, "当前版本不支持删除闲鱼商品")
		return
	}
	// deleted、err 分别表示平台是否确认删除和调用的错误。
	deleted, err := deleter.DeleteOffShelf(r.Context(), userID, cookieID, itemID)
	if !deleted {
		switch {
		case errors.Is(err, itemapp.ErrDeleteRequiresOffShelf):
			writeErrCode(w, http.StatusConflict, "item_requires_off_shelf", err.Error(), "")
		case errors.Is(err, itemapp.ErrDownShelfUnsupported):
			writeErr(w, http.StatusNotImplemented, "当前版本不支持删除闲鱼商品")
		case errors.Is(err, itemapp.ErrDownShelfCredentialChanged):
			writeErr(w, http.StatusConflict, "账号凭证已变化，请刷新账号后重试")
		default:
			writeInternalErr(w, r, http.StatusBadGateway, "闲鱼未确认商品删除，请先核对商品状态", err)
		}
		return
	}
	// cleanupCtx、cancel 避免浏览器关闭后跳过已确认删除商品的本地清理。
	cleanupCtx, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), 5*time.Second)
	defer cancel()
	if cleanupErr := s.itemCatalogMutationApplication().Delete(cleanupCtx, cookieID, itemID); cleanupErr != nil {
		writeInternalErr(w, r, http.StatusInternalServerError, "闲鱼已删除商品，Ydisks 记录清理失败，可用「移除 Ydisks 记录」完成清理", cleanupErr)
		return
	}
	if err != nil {
		logInternalFailure(r.Context(), http.StatusBadGateway, err)
	}
	setNoStore(w)
	writeJSON(w, http.StatusOK, operationResponse{Success: true})
}

// listOffShelfItems 读取当前账号一页已下架商品供页面选择。
func (s *Server) listOffShelfItems(w http.ResponseWriter, r *http.Request) {
	// cookieID 是卖家账号标识。
	cookieID := strings.TrimSpace(chi.URLParam(r, "cookie_id"))
	if !s.requireCookieOwnership(w, r, cookieID) {
		return
	}
	// page 是用户请求的正整数页码。
	page := atoiDefault(r.URL.Query().Get("page"), 1)
	if page < 1 {
		writeErr(w, http.StatusBadRequest, "页码无效")
		return
	}
	// reader、ok 检查卖家列表服务是否已启用。
	reader, ok := s.itemPlatformLifecycleApplication().(itemapp.ItemOffShelfListPort)
	if !ok {
		writeErr(w, http.StatusServiceUnavailable, "已下架商品列表服务暂不可用")
		return
	}
	// result、err 是平台返回的商品页及错误。
	result, err := reader.ListOffShelf(r.Context(), authSess(r).UserID, cookieID, page)
	if err != nil {
		writeInternalErr(w, r, http.StatusBadGateway, "读取闲鱼已下架商品失败", err)
		return
	}
	setNoStore(w)
	writeJSON(w, http.StatusOK, result)
}

// relistOffShelfItem 仅操作当前用户拥有的卖家账号。
func (s *Server) relistOffShelfItem(w http.ResponseWriter, r *http.Request) {
	account, item, user, ok := s.itemStockIdentity(w, r)
	if !ok {
		return
	}
	service, ok := s.itemPlatformLifecycleApplication().(interface {
		RelistOffShelf(context.Context, int64, string, string) error
	})
	if !ok {
		writeErr(w, http.StatusNotImplemented, "当前版本不支持重新上架")
		return
	}
	err := service.RelistOffShelf(r.Context(), user, account, item)
	switch {
	case errors.Is(err, itemapp.ErrRelistEditUnsupported):
		writeErrCode(w, http.StatusConflict, "relist_unsupported", "闲鱼不支持此类目的网页端重新上架", "")
	case errors.Is(err, itemapp.ErrRelistSessionExpired):
		writeErr(w, http.StatusConflict, "闲鱼账号登录会话已失效")
	case errors.Is(err, itemapp.ErrRelistRiskVerification):
		writeErr(w, http.StatusConflict, "闲鱼要求安全验证，重新上架未完成")
	case errors.Is(err, itemapp.ErrShelfCatalogWrite):
		writeErrCode(w, http.StatusBadGateway, "catalog_refresh_failed", itemapp.ErrShelfCatalogWrite.Error(), "")
	case errors.Is(err, itemapp.ErrDeleteRequiresOffShelf):
		writeErr(w, http.StatusConflict, "目标商品已不在当前账号的下架列表，请刷新")
	case err != nil:
		writeInternalErr(w, r, http.StatusBadGateway, "闲鱼未确认重新上架，请刷新列表核对", err)
	default:
		setNoStore(w)
		writeJSON(w, http.StatusOK, operationResponse{Success: true})
	}
}
