package server

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"

	itemapp "xianyu-go/internal/application/items"
)

// itemCopyPreviewRequest 指定本次商品同步的目标账号及可选库存。
type itemCopyPreviewRequest struct {
	// TargetCookieID 是将要发布商品的账号。
	TargetCookieID string `json:"target_cookie_id"`
	// Quantity 为零时按 1 件预检。
	Quantity int `json:"quantity"`
	// TargetItemID 指定覆盖更新的既有目标商品。
	TargetItemID string `json:"target_item_id"`
	// RetrySingleStock 恢复已被平台明确拒绝的多库存任务。
	RetrySingleStock bool `json:"retry_single_stock"`
}

// itemCopyPreviewResponse 返回可恢复的批次以及待绑定的发货规则摘要。
type itemCopyPreviewResponse struct {
	// Batch 是持久化的单商品批次。
	Batch itemPublishBatchResponse `json:"batch"`
	// RuleName 是源商品付款发货规则的显示名称。
	RuleName string `json:"rule_name"`
	// RuleEnabled 表示发货规则将按源规则的状态启用。
	RuleEnabled bool `json:"rule_enabled"`
	// TargetItemID 是将要就地编辑的目标商品，新增时为空。
	TargetItemID string `json:"target_item_id,omitempty"`
	// ReplacesItemID 是旧关联商品已离开卖家目录时展示给用户的原 ID。
	ReplacesItemID string `json:"replaces_item_id,omitempty"`
	// PreviousTitle 是预检时读到的线上目标标题。
	PreviousTitle string `json:"previous_title,omitempty"`
}

// previewItemCopy 校验两个账号的归属，读取线上商品和已有发货规则，并准备单商品发布批次。
func (s *Server) previewItemCopy(w http.ResponseWriter, r *http.Request) {
	// sourceID、itemID 和 userID 是通过归属校验的源账号、商品及操作者。
	sourceID, itemID, userID, ok := s.itemStockIdentity(w, r)
	if !ok {
		return
	}
	// request 保存浏览器提交的目标账号及库存。
	var request itemCopyPreviewRequest
	if err := decodeJSON(r, &request); err != nil {
		writeErr(w, http.StatusBadRequest, "同步请求格式错误")
		return
	}
	// targetID 是去除首尾空白后的目标账号标识。
	targetID := strings.TrimSpace(request.TargetCookieID)
	if targetID == "" || targetID == sourceID || request.Quantity < 0 || request.Quantity > itemapp.StockMax {
		writeErr(w, http.StatusBadRequest, "请选择其他账号，并填写有效库存")
		return
	}
	if !s.requireCookieOwnership(w, r, targetID) {
		return
	}
	if strings.TrimSpace(request.TargetItemID) != "" {
		writeErr(w, http.StatusBadRequest, "同步目标由源商品 ID 与目标账号的历史关联确定")
		return
	}
	// ctx 控制本次线上资料读取及数据库写入。
	ctx := r.Context()
	// batchID 唯一标识该源商品与目标账号组合，用于恢复操作及阻止并发重复发布。
	batchID := itemapp.CopyBatchID(userID, sourceID, itemID, targetID)
	if request.RetrySingleStock {
		// manager、supported 是批次服务的库存修正能力。
		manager, supported := s.itemBatchManagementApplication().(interface {
			ResetCopyStock(context.Context, int64, string) error
		})
		if !supported {
			writeErr(w, http.StatusNotImplemented, "同步库存修正未启用")
			return
		}
		// resetErr 是原任务的预检恢复结果。
		resetErr := manager.ResetCopyStock(ctx, userID, batchID)
		if errors.Is(resetErr, itemapp.ErrBatchNotFound) {
			writeErr(w, http.StatusNotFound, "商品同步任务不存在")
			return
		}
		if errors.Is(resetErr, itemapp.ErrBatchInvalidState) || errors.Is(resetErr, itemapp.ErrBatchConflict) {
			writeErr(w, http.StatusConflict, "同步任务状态已变化，请重新打开窗口核对")
			return
		}
		if resetErr != nil {
			writeInternalErr(w, r, http.StatusInternalServerError, "修正同步库存失败", resetErr)
			return
		}
	}
	// previous、lookupErr 是同一来源与目标账号已有的发布任务。
	previous, lookupErr := s.itemBatchManagementApplication().GetBatch(ctx, userID, batchID)
	if lookupErr != nil && !errors.Is(lookupErr, itemapp.ErrBatchNotFound) {
		writeInternalErr(w, r, http.StatusInternalServerError, "查询商品同步批次失败", lookupErr)
		return
	}
	// manager 读取两个方向的成功发布关系并管理独立的原地更新任务。
	manager, ok := s.itemBatchManagementApplication().(interface {
		CopyOriginInAccount(context.Context, int64, string, string, string) (string, error)
		NextLinkedUpdate(context.Context, int64, string) (string, *itemapp.BatchDetails, error)
		RefreshLinkedPreview(context.Context, int64, string, *itemapp.BatchDetails, *itemapp.BatchPreviewRow) (string, *itemapp.BatchDetails, error)
	})
	if !ok {
		writeErr(w, http.StatusServiceUnavailable, "同步更新服务未启用")
		return
	}
	// 反向同步优先回到原始商品，即使旧版已在原账号额外发布过副本。
	linkedItem, originErr := manager.CopyOriginInAccount(ctx, userID, sourceID, itemID, targetID)
	if originErr != nil {
		writeInternalErr(w, r, http.StatusConflict, "无法确定原商品关联，已停止同步", originErr)
		return
	}
	if linkedItem == "" && lookupErr == nil {
		if len(previous.Rows) != 1 || previous.Rows[0].Status != "success" {
			s.writeItemCopyPreview(w, r, previous)
			return
		}
		original := previous.Rows[0]
		if original.ItemID == "" || original.CookieID != targetID {
			writeErr(w, http.StatusConflict, "历史同步记录缺少有效的目标商品 ID")
			return
		}
		linkedItem = original.ItemID
	}
	// 出现历史关联时，以此刻的卖家目录决定原地更新、提示重新上架或新建。
	originalBatchID := batchID
	former := ""
	if linkedItem != "" {
		reader, ok := s.itemStockApplication().(interface {
			SellerItemState(context.Context, int64, string, string) (string, error)
		})
		if !ok {
			writeErr(w, http.StatusServiceUnavailable, "无法核实目标账号当前目录")
			return
		}
		seen := map[string]bool{}
		for linkedItem != "" {
			if seen[linkedItem] {
				writeErr(w, http.StatusConflict, "历史目标商品关联有冲突")
				return
			}
			seen[linkedItem] = true
			state, err := reader.SellerItemState(ctx, userID, targetID, linkedItem)
			if err != nil {
				writeInternalErr(w, r, http.StatusBadGateway, "无法完整读取目标账号的闲鱼商品目录，请稍后刷新", err)
				return
			}
			if state == "active" {
				break
			}
			if state == "off_shelf" {
				writeErr(w, http.StatusConflict, "关联商品 "+linkedItem+" 已下架，请在目标账号的「已下架」列表重新上架")
				return
			}
			if state != "absent" {
				writeErr(w, http.StatusConflict, "关联商品 "+linkedItem+" 当前未处于可同步的在售状态")
				return
			}
			former = linkedItem
			batchID = itemapp.CopyReplacementBatchID(originalBatchID, former)
			next, err := s.itemBatchManagementApplication().GetBatch(ctx, userID, batchID)
			if errors.Is(err, itemapp.ErrBatchNotFound) {
				linkedItem = ""
				break
			}
			if err != nil {
				writeInternalErr(w, r, http.StatusInternalServerError, "读取重新发布批次失败", err)
				return
			}
			if len(next.Rows) != 1 || next.Rows[0].Status != "success" {
				s.writeItemCopyPreview(w, r, next)
				return
			}
			if next.Rows[0].CookieID != targetID || next.Rows[0].ItemID == "" {
				writeErr(w, http.StatusConflict, "新发布批次缺少有效的目标商品")
				return
			}
			linkedItem = next.Rows[0].ItemID
			former = ""
		}
		if linkedItem != "" && (lookupErr != nil || len(previous.Rows) != 1 || previous.Rows[0].ItemID != linkedItem) {
			batchID = itemapp.CopyReplacementBatchID(originalBatchID, linkedItem)
		}
	}
	originalBatchID = batchID
	var pending *itemapp.BatchDetails
	if linkedItem != "" {
		batchID, pending, lookupErr = manager.NextLinkedUpdate(ctx, userID, batchID)
		if lookupErr != nil {
			writeInternalErr(w, r, http.StatusInternalServerError, "读取商品更新记录失败", lookupErr)
			return
		}
		if pending != nil && pending.Batch.Status != "preview" {
			s.writeItemCopyPreview(w, r, *pending)
			return
		}
	}
	// sourceReader、ok 是商品应用已装配的线上编辑详情能力。
	sourceReader, ok := s.itemStockApplication().(itemapp.ItemCopySourcePort)
	if !ok {
		writeErr(w, http.StatusNotImplemented, "当前版本不支持读取商品同步资料")
		return
	}
	// previewer、ok 是既有批量发布应用的结构化预检能力。
	previewer, ok := s.itemBatchPreviewApplication().(interface {
		PreviewRows(context.Context, itemapp.BatchPreviewInput, []itemapp.BatchPreviewRow) ([]itemapp.BatchPreviewRow, error)
	})
	if !ok {
		writeErr(w, http.StatusNotImplemented, "商品结构化发布预检未启用")
		return
	}
	// 源商品必须存在于所属账号目录。
	if _, err := s.itemCatalogApplication().Get(ctx, sourceID, itemID); err != nil {
		writeErr(w, http.StatusNotFound, "源商品不存在，请刷新商品列表")
		return
	}
	// source、sourceErr 是当前线上源商品和读取结果。
	source, sourceErr := sourceReader.GetCopySource(ctx, userID, sourceID, itemID)
	if sourceErr != nil {
		writeInternalErr(w, r, http.StatusBadGateway, "读取闲鱼商品失败，需核对源账号在线状态及商品是否为在售单规格", sourceErr)
		return
	}
	// rules、ruleErr 是用户已有的自动化规则和读取错误。
	rules, ruleErr := s.automationRulesApplication().ListForUser(ctx, userID)
	if ruleErr != nil {
		writeInternalErr(w, r, http.StatusInternalServerError, "读取源商品发货规则失败", ruleErr)
		return
	}
	// rule、selectionErr 是与源商品明确关联的付款规则及选择错误。
	rule, selectionErr := itemapp.SelectCopyRule(rules, sourceID, itemID)
	if selectionErr != nil {
		writeErr(w, http.StatusBadRequest, selectionErr.Error())
		return
	}
	// row 保存商品和付款规则的快照。
	row := itemapp.NewCopyRow(source, rule, targetID, request.Quantity)
	row.Automation.CopySourceAccount = sourceID
	row.Automation.CopySourceItemID = itemID
	row.Automation.CopyReplacesItemID = former
	if linkedItem != "" {
		// target 是使用绑定目标卖家会话回读的在售单规格商品。
		target, err := sourceReader.GetCopySource(ctx, userID, targetID, linkedItem)
		if err != nil {
			writeInternalErr(w, r, http.StatusBadGateway, "无法读取已关联目标商品 "+linkedItem+"，请核对在售状态及账号会话", err)
			return
		}
		// 匹配多个目标付款规则时在编辑商品之前报告歧义。
		count := 0
		for _, entry := range rules {
			if entry.CookieID == targetID && entry.ItemID == linkedItem && entry.TriggerType == rule.TriggerType {
				count++
			}
		}
		if count > 1 {
			writeErr(w, http.StatusConflict, "目标商品已有多条付款发货规则，请先核对")
			return
		}
		row.Automation.CopyTargetItemID = linkedItem
		row.Automation.CopyPreviousTitle = target.Title
		row.Quantity = target.Quantity
		refreshed, saved, err := manager.RefreshLinkedPreview(ctx, userID, originalBatchID, pending, &row)
		if err != nil {
			writeInternalErr(w, r, http.StatusConflict, "预检已变化，请重新读取", err)
			return
		}
		if saved != nil {
			s.writeItemCopyPreview(w, r, *saved)
			return
		}
		if refreshed != "" {
			batchID = refreshed
		}
	}
	// rows、previewErr 保存既有发布预检的验证结果。
	rows, previewErr := previewer.PreviewRows(ctx, itemapp.BatchPreviewInput{UserID: userID, DefaultCookieID: targetID}, []itemapp.BatchPreviewRow{row})
	if previewErr != nil {
		writeInternalErr(w, r, http.StatusInternalServerError, "商品同步预检失败", previewErr)
		return
	}
	if len(rows[0].Errors) != 0 {
		writeErr(w, http.StatusBadRequest, strings.Join(rows[0].Errors, "；"))
		return
	}
	// persistErr 是预检保存错误，并发提交可能已建立相同批次。
	_, persistErr := s.itemBatchPreviewPersistenceApplication().Persist(ctx, itemapp.BatchPreviewPersistenceBatch{
		ID: batchID, UserID: userID, DefaultCookieID: targetID, Filename: "跨账号同步",
	}, rows)
	// details、detailsErr 是保存后的批次记录和读取错误。
	details, detailsErr := s.itemBatchManagementApplication().GetBatch(ctx, userID, batchID)
	if detailsErr != nil {
		writeInternalErr(w, r, http.StatusInternalServerError, "保存商品同步预检失败", errors.Join(persistErr, detailsErr))
		return
	}
	s.writeItemCopyPreview(w, r, details)
}

// writeItemCopyPreview 发送已经持久化的批次状态及待关联规则。
func (s *Server) writeItemCopyPreview(w http.ResponseWriter, r *http.Request, details itemapp.BatchDetails) {
	// automation 是仅用于读取规则名称和启用状态的持久化配置。
	var automation itemapp.BatchPreviewAutomation
	if len(details.Rows) != 1 || json.Unmarshal([]byte(details.Rows[0].AutomationJSON), &automation) != nil || automation.CopyPaidRule == nil {
		writeInternalErr(w, r, http.StatusInternalServerError, "读取商品同步批次失败", errors.New("同步批次缺少规则快照"))
		return
	}
	// batch 将旧任务的明确库存拒绝映射成同步弹窗可修正的错误。
	batch := publishBatchApplicationToResponse(details.Batch, details.Rows)
	if itemapp.CopyStockRejected(details.Rows[0]) {
		batch.Rows[0].FailureKind = string(itemapp.PublishErrorStockPermissionMissing)
		batch.Rows[0].ErrorMessage = itemapp.ErrCopyStockPermission.Error()
	}
	writeJSON(w, http.StatusOK, itemCopyPreviewResponse{Batch: batch,
		TargetItemID: automation.CopyTargetItemID, PreviousTitle: automation.CopyPreviousTitle, ReplacesItemID: automation.CopyReplacesItemID, RuleName: automation.CopyPaidRule.Name, RuleEnabled: automation.CopyPaidRule.Enabled})
}
