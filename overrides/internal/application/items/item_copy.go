package items

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"

	automationapp "xianyu-go/internal/application/automation"
)

// CopySource 是已登录闲鱼账号中的商品快照。
type CopySource struct {
	// Title、Description 分别是线上商品标题和描述正文。
	Title, Description string
	// PriceCents 是商品当前售价（分）。
	PriceCents int64
	// Images 是商品全部图片地址。
	Images []string
	// Quantity 是平台当前库存。
	Quantity int
	// Category 是商品发布类目。
	Category BatchPreviewCategory
}

// ItemCopySourcePort 提供只读商品编辑详情能力。
type ItemCopySourcePort interface {
	GetCopySource(context.Context, int64, string, string) (CopySource, error)
}

// SellerItemState 读取两个卖家目录中的线上状态。
func (s *ItemStockService) SellerItemState(ctx context.Context, userID int64, account, item string) (string, error) {
	port, ok := s.port.(interface {
		SellerItemState(context.Context, int64, string, string) (string, error)
	})
	if !ok {
		return "", ErrStockUnsupported
	}
	return port.SellerItemState(ctx, userID, account, item)
}

// CopyReplacementBatchID 保留旧发布记录，为已离开卖家目录的旧 ID 建立可恢复的新建批次。
func CopyReplacementBatchID(original, former string) string {
	digest := sha256.Sum256([]byte(original + "\x00" + former))
	return fmt.Sprintf("batch_copy_replacement_%x", digest[:12])
}

// GetCopySource 读取使用同一卖家会话的商品编辑详情。
func (service *ItemStockService) GetCopySource(ctx context.Context, userID int64, cookieID, itemID string) (CopySource, error) {
	// port、ok 表示已装配的编辑详情适配器是否支持同步商品。
	port, ok := service.port.(ItemCopySourcePort)
	if !ok {
		return CopySource{}, ErrStockUnsupported
	}
	return port.GetCopySource(ctx, userID, cookieID, itemID)
}

// NewCopyRow 为单规格虚拟商品建立发布行，同时保存其付款发货规则快照。
func NewCopyRow(source CopySource, rule automationapp.Rule, targetID string, quantity int) BatchPreviewRow {
	// copiedRule 保存源规则的行为字段，商品 ID 由发布队列取平台结果回填。
	copiedRule := automationapp.RuleInput{
		CookieID: targetID, Name: rule.Name, TriggerType: rule.TriggerType, Enabled: rule.Enabled,
		Priority: rule.Priority, ConfigJSON: rule.ConfigJSON, SKUMigrationStatus: rule.SKUMigrationStatus,
		Actions: make([]automationapp.ActionInput, 0, len(rule.Actions)),
	}
	// delivery 保存需经已有卡密和模板预检校验的动作。
	delivery := BatchPreviewCardAutomation{}
	// action 是待复制的付款发货动作。
	for _, action := range rule.Actions {
		copiedRule.Actions = append(copiedRule.Actions, automationapp.ActionInput{
			ActionType: action.ActionType, CardID: action.CardID, DeliveryCount: action.DeliveryCount,
			MessageTemplate: action.MessageTemplate, DelaySeconds: action.DelaySeconds, ConfigJSON: action.ConfigJSON,
			Enabled: action.Enabled, SortOrder: action.SortOrder, DeliveryTemplateID: action.DeliveryTemplateID,
			TemplateBindings: action.TemplateBindings, CustomVariables: action.CustomVariables,
		})
		if !rule.Enabled || !action.Enabled || (action.ActionType != automationapp.ActionSendCard && action.ActionType != automationapp.ActionSendTemplate) {
			continue
		}
		// validationAction 保留已有预检所需的动作参数。
		validationAction := BatchPreviewCardAction{ActionType: action.ActionType, CardID: action.CardID,
			DeliveryCount: action.DeliveryCount, DelaySeconds: action.DelaySeconds,
			DeliveryTemplateID: action.DeliveryTemplateID, CustomVariables: action.CustomVariables}
		// binding 是要验证归属和状态的卡券组绑定。
		for _, binding := range action.TemplateBindings {
			validationAction.TemplateBindings = append(validationAction.TemplateBindings, BatchPreviewTemplateBinding{
				VariableKey: binding.VariableKey, CardID: binding.CardID, DeliveryCount: binding.DeliveryCount,
			})
		}
		delivery.Enabled = true
		delivery.Actions = append(delivery.Actions, validationAction)
	}
	if quantity == 0 {
		quantity = 1
	}
	return BatchPreviewRow{
		CookieID: targetID, Title: source.Title, Description: source.Description, Quantity: quantity,
		Price: fmt.Sprintf("%d.%02d", source.PriceCents/100, source.PriceCents%100), PostageMode: "none",
		Images: source.Images, Category: source.Category,
		Automation: BatchPreviewAutomation{PaidDelivery: delivery, CopyPaidRule: &copiedRule},
	}
}

// SelectCopyRule 选择明确关联到源商品的付款发货规则，并拒绝有歧义或存在缺失配置的快照。
func SelectCopyRule(rules []automationapp.Rule, cookieID, itemID string) (automationapp.Rule, error) {
	// matched 保存唯一与商品绑定的付款发货规则。
	var matched automationapp.Rule
	// rule 是候选自动化规则。
	for _, rule := range rules {
		if rule.CookieID != cookieID || rule.ItemID != itemID || rule.TriggerType != automationapp.TriggerOrderPaid {
			continue
		}
		if matched.ID != 0 {
			return automationapp.Rule{}, fmt.Errorf("源商品关联了多条付款发货规则，请在规则页核对")
		}
		matched = rule
	}
	if matched.ID == 0 {
		return automationapp.Rule{}, fmt.Errorf("源商品需要关联一条商品级付款发货规则")
	}
	if status := strings.TrimSpace(matched.SKUMigrationStatus); status != "" && status != "ready" {
		return automationapp.Rule{}, fmt.Errorf("源商品发货规则需要先完成规格配置")
	}
	return matched, nil
}

// CopyBatchID 根据操作者和商品账号组合返回稳定发布批次标识。
func CopyBatchID(userID int64, sourceID, itemID, targetID string) string {
	// digest 是有分隔符的商品账号摘要，避免不同组合产生相同键。
	digest := sha256.Sum256([]byte(fmt.Sprintf("%d\x00%s\x00%s\x00%s", userID, sourceID, itemID, targetID)))
	return fmt.Sprintf("batch_copy_%x", digest[:12])
}

// linkedUpdatePrefix 区分从成功批次自动解析的目标与历史手工指定目标的任务。
const linkedUpdatePrefix = "batch_copy_update_link_"

// IsLinkedCopyUpdate 识别只允许编辑历史绑定目标的任务。
func IsLinkedCopyUpdate(id string) bool { return strings.HasPrefix(id, linkedUpdatePrefix) }

// CopyOriginInAccount 沿首次发布关系定位目标账号中的原商品。旧版来源以完整批次哈希精确核对。
func (s *BatchManagementService) CopyOriginInAccount(ctx context.Context, userID int64, account, item, target string) (string, error) {
	repo, ok := s.repository.(interface {
		VerifiedLink(context.Context, int64, string, string, string) (string, error)
		CopyOriginRows(context.Context, int64, string, string) (map[string]string, error)
		KnownCopyItems(context.Context, int64) ([][2]string, error)
	})
	if !ok {
		return "", ErrBatchInvalidState
	}
	if verified, err := repo.VerifiedLink(ctx, userID, account, item, target); err != nil || verified != "" {
		return verified, err
	}
	rows, err := repo.CopyOriginRows(ctx, userID, account, item)
	if err != nil {
		return "", err
	}
	var candidates [][2]string
	var origin string
	for id, raw := range rows {
		if !IsCopyBatch(id) || IsCopyUpdateBatch(id) {
			continue
		}
		var config BatchPreviewAutomation
		if err := json.Unmarshal([]byte(raw), &config); err != nil {
			return "", err
		}
		a, i := config.CopySourceAccount, config.CopySourceItemID
		if a == "" || i == "" {
			if candidates == nil {
				candidates, err = repo.KnownCopyItems(ctx, userID)
				if err != nil {
					return "", err
				}
			}
			for _, pair := range candidates {
				if CopyBatchID(userID, pair[0], pair[1], account) == id {
					a, i = pair[0], pair[1]
					break
				}
			}
		}
		expected := CopyBatchID(userID, a, i, account)
		if config.CopyReplacesItemID != "" {
			expected = CopyReplacementBatchID(expected, config.CopyReplacesItemID)
		}
		if a == "" || i == "" || expected != id {
			return "", errors.New("无法核实历史复制的源商品 ID，已停止新增")
		}
		if a != target {
			continue
		}
		if origin != "" && origin != i {
			return "", errors.New("历史同步关联到多个原商品，已停止新增")
		}
		origin = i
	}
	return origin, nil
}

// RefreshLinkedPreview 比较保存的预检快照，资料已变更时仅撤销未启动的一项。
func (s *BatchManagementService) RefreshLinkedPreview(ctx context.Context, userID int64, original string, pending *BatchDetails, row *BatchPreviewRow) (string, *BatchDetails, error) {
	raw, err := json.Marshal(row)
	if err != nil {
		return "", nil, err
	}
	row.Automation.CopySnapshot = fmt.Sprintf("%x", sha256.Sum256(raw))
	if pending == nil {
		return "", nil, nil
	}
	if len(pending.Rows) != 1 {
		return "", nil, ErrBatchInvalidState
	}
	var old BatchPreviewAutomation
	if err := json.Unmarshal([]byte(pending.Rows[0].AutomationJSON), &old); err != nil {
		return "", nil, err
	}
	if old.CopySnapshot == row.Automation.CopySnapshot {
		return pending.Batch.ID, pending, nil
	}
	repo, ok := s.repository.(interface {
		SupersedeCopyPreview(context.Context, int64, string) error
	})
	if !ok {
		return "", nil, ErrBatchInvalidState
	}
	if err := repo.SupersedeCopyPreview(ctx, userID, pending.Batch.ID); err != nil {
		return "", nil, err
	}
	return s.NextLinkedUpdate(ctx, userID, original)
}

// NextLinkedUpdate 复用未结束的更新预检，为已成功或已取消的任务分配下一序号。
// 并发预检生成同一个批次主键，因此只能启动同一份快照。
func (s *BatchManagementService) NextLinkedUpdate(ctx context.Context, userID int64, original string) (string, *BatchDetails, error) {
	repo, ok := s.repository.(interface {
		LatestCopyUpdateID(context.Context, int64, string) (string, error)
	})
	if !ok {
		return "", nil, ErrBatchInvalidState
	}
	prefix := linkedUpdatePrefix + strings.TrimPrefix(original, "batch_copy_") + "_"
	last, err := repo.LatestCopyUpdateID(ctx, userID, prefix)
	if err != nil {
		return "", nil, err
	}
	var generation uint64
	if last != "" {
		batch, err := s.GetBatch(ctx, userID, last)
		if err != nil {
			return "", nil, err
		}
		if batch.Batch.Status != "completed" && batch.Batch.Status != "canceled" {
			return last, &batch, nil
		}
		generation, err = strconv.ParseUint(strings.TrimPrefix(last, prefix), 10, 64)
		if err != nil {
			return "", nil, err
		}
	}
	return fmt.Sprintf("%s%016d", prefix, generation+1), nil, nil
}

// IsCopyUpdateBatch 判断批次是否编辑已有目标商品。
func IsCopyUpdateBatch(batchID string) bool {
	return strings.HasPrefix(batchID, "batch_copy_update_")
}

// IsCopyBatch 表示批次来自商品页的跨账号同步。
func IsCopyBatch(batchID string) bool {
	return strings.HasPrefix(batchID, "batch_copy_")
}

// ErrCopyEditUnsupported 是平台对当前类目网页编辑的明确业务拒绝。
var ErrCopyEditUnsupported = errors.New("闲鱼不支持此类目通过网页端编辑，原商品和付款规则未更新")

// CopyEditUnsupportedKind 阻止批量队列重放明确拒绝的编辑请求。
const CopyEditUnsupportedKind = "copy_edit_unsupported"

// LegacyCopyEditRefusal 只识别老版本把特定明确拒绝包装成远端未知的记录。
func LegacyCopyEditRefusal(row BatchRow) bool {
	const legacy = "远端发布调用失败且结果未知: 该商品类目暂不支持网页端编辑，请在闲鱼 App 中修改库存；远端结果未能可靠落库，禁止自动重试，请人工核对闲鱼商品列表"
	return IsLinkedCopyUpdate(row.BatchID) && row.Status == "failed" && row.ItemID == "" && row.FailureKind == "uncertain_remote" && row.ErrorMessage == legacy
}

// ErrCopyStockPermission 表示平台明确拒绝跨账号多库存发布，用户可调整库存。
var ErrCopyStockPermission = errors.New("目标账号暂不支持发布多件库存，请改为 1 件后重新确认")

// CopyStockRejected 识别可以修正库存的失败，包括旧版本记录的明确业务拒绝。
func CopyStockRejected(row BatchRow) bool {
	if row.Status != "failed" || row.ItemID != "" || row.Quantity <= 1 {
		return false
	}
	return row.FailureKind == string(PublishErrorStockPermissionMissing) ||
		(row.FailureKind == "uncertain_remote" && strings.HasPrefix(row.ErrorMessage,
			"远端发布调用失败且结果未知: FAIL_BIZ_ITEM_ERROR_MULTI_INVENTORY_ITEM_CAN_NOT_PUBLISH::"))
}

// ResetCopyStock 把明确拒绝多库存的单商品批次恢复为 1 件预检。
func (s *BatchManagementService) ResetCopyStock(ctx context.Context, userID int64, batchID string) error {
	// repo 是支持原子恢复同步批次的存储端口。
	repo, ok := s.repository.(interface {
		ResetCopyStock(context.Context, int64, string, BatchRow) error
	})
	if !ok || !IsCopyBatch(batchID) {
		return ErrBatchInvalidState
	}
	// batch、err 是当前用户拥有的任务及其明细。
	batch, err := s.GetBatch(ctx, userID, batchID)
	if err != nil {
		return err
	}
	if len(batch.Rows) != 1 {
		return ErrBatchInvalidState
	}
	// row 是本次库存修正涉及的唯一商品。
	row := batch.Rows[0]
	if batch.Batch.Status == "preview" && row.Quantity == 1 {
		return nil
	}
	if batch.Batch.Status != "failed" || !CopyStockRejected(row) {
		return ErrBatchInvalidState
	}
	return repo.ResetCopyStock(ctx, userID, batchID, row)
}

// ErrCopyHistoryRequired 表示任务保存了远端结果检查点或尚未确认的写操作。
var ErrCopyHistoryRequired = errors.New("此同步记录用于识别已发布或待核对的商品")
