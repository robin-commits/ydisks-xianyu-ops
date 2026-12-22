package adapter

import (
	"context"
	"errors"
	"log/slog"
	"strconv"
	"time"

	items "xianyu-go/internal/application/items"
	"xianyu-go/internal/db"
	"xianyu-go/internal/xianyu/mtop"
)

// soldPlatform 限定在卖家目录和同 ID 编辑。没有创建商品、发货或删除能力。
type soldPlatform interface {
	FetchOffShelfItems(context.Context, string, int) ([]mtop.OffShelfItem, bool, string, error)
	FetchItemEditDetail(context.Context, string, string) (*mtop.ItemEditDetail, error)
	SubmitSoldItem(context.Context, string, string, *mtop.ItemEditDetail, func() bool) (string, error)
}

// checkReason 每阶段只读最新一页。找不到可能是状态尚未传播；出现未知或冲突原因必须停止。
func checkReason(ctx context.Context, c soldPlatform, value, id string) (string, string, error) {
	// rows、updated、err 是按当前卖家身份取得的目录、会话增量与请求结果。
	rows, _, updated, err := c.FetchOffShelfItems(ctx, value, 1)
	if updated != "" {
		value = updated
	}
	if err != nil {
		return "read_error", value, err
	}
	// state 初始等待，只有唯一一条匹配且原因明确才进入复核。
	state := "wait"
	// row 只能用当前账号的完整商品编号匹配，禁止按标题推断。
	for _, row := range rows {
		if row.ID != id {
			continue
		}
		if state != "wait" || !items.ConfirmedSoldReason(row.Reason) {
			return "not_sold", value, nil
		}
		state = "sold"
	}
	return state, value, nil
}

// checkSoldItem 最多五个业务请求：下架目录、详情、再核对目录、一次提交、回读。
// guard 在最终提交前检查开关、归属、人工下架和新订单。写入不明确时禁止再次提交。
func checkSoldItem(ctx context.Context, c soldPlatform, value, id string, guard func() bool) (string, string, error) {
	// state、current、err 贯穿本次操作，所有请求使用同一会话。
	state, current, err := checkReason(ctx, c, value, id)
	if err != nil || state != "sold" {
		return state, current, err
	}
	// detail 是将用于全量编辑的真实平台快照。
	detail, err := c.FetchItemEditDetail(ctx, current, id)
	if err != nil || detail == nil || detail.ItemID != id {
		return "read_error", current, err
	}
	if detail.UpdatedCookies != "" {
		current = detail.UpdatedCookies
	}
	// eligible 仅表示详情满足要求，正式提交前仍需第二次确认下架原因。
	eligible := mtop.SoldOutDetail(detail, id)
	// code、parseErr 将诊断信息限制为状态数字，不记录商品、账号或原始响应。
	code, parseErr := strconv.ParseInt(detail.Status, 10, 16)
	slog.InfoContext(ctx, "售出复查编辑详情", "status_code", code, "numeric_status", parseErr == nil, "stock", detail.Quantity, "multi", detail.MultiSpec, "eligible", eligible)
	if !eligible {
		if detail.Status == "0" {
			return "wait", current, nil
		}
		return "status_conflict", current, nil
	}
	state, current, err = checkReason(ctx, c, current, id)
	if err != nil || state != "sold" {
		return state, current, err
	}
	if ctx.Err() != nil || !guard() {
		return "cancelled", current, nil
	}
	// updated 是唯一一次提交返回的会话。
	updated, err := c.SubmitSoldItem(ctx, current, id, detail, guard)
	if err != nil {
		return "write_unknown", current, err
	}
	if updated != "" {
		current = updated
	}
	// after 只做一次回读，不使用本地状态推断成功。
	after, err := c.FetchItemEditDetail(ctx, current, id)
	if err != nil || after == nil || after.ItemID != id {
		return "unconfirmed", current, err
	}
	if after.UpdatedCookies != "" {
		current = after.UpdatedCookies
	}
	if after.Status != "0" || after.Quantity < 1 {
		return "unconfirmed", current, nil
	}
	return "restored", current, nil
}

// reviewSale 按既有商品编辑端口的新鲜凭证、账号节流与会话持久化规则执行一轮复查。
func (p *ItemPublishPort) reviewSale(ctx context.Context, j db.SaleCheck) (string, bool) {
	// valid 用最新本地事实核对任务资格，失败时拒绝任何上架。
	valid := func() bool { return p.store.SaleStillEligible(ctx, j, time.Now().Unix()) }
	if !valid() {
		return "cancelled", false
	}
	// status 记录请求进展，只有只读的等待结果允许进入下一轮。
	status := "read_error"
	// persist、callErr 分别对应会话写回、平台调用结果，日志不输出原始响应。
	persist, callErr := p.runItemEditCall(mtop.WithBackgroundPacing(ctx), j.Owner, j.Account, 50*time.Second, items.ErrRelistCredentialChanged,
		// sc、client、value 属于同一个已复核卖家会话，只在本次有界调用中使用。
		func(sc context.Context, client mtop.Client, value string) (string, error) {
			// port、ok 确认客户端支持按真实售出原因恢复。
			port, ok := client.(soldPlatform)
			if !ok {
				return "", items.ErrRelistUnsupported
			}
			// updated、err 是最终会话和调用结果。
			var updated string
			// err 允许区分平台错误和无下架记录。
			var err error
			status, updated, err = checkSoldItem(sc, port, value, j.Item,
				// 复核期间凭证已替换时，旧会话不能继续提交。
				func() bool {
					if !valid() {
						return false
					}
					// account、loadErr 核对凭证值和归属，原文仅在进程内比较。
					account, loadErr := p.store.Cookies.GetCookiePlatformRuntimeData(sc, j.Account)
					return loadErr == nil && account.UserID == j.Owner && account.Value == value
				})
			return updated, err
		}, mapRelistError)
	switch {
	case mtop.IsRiskVerificationErr(callErr) || errors.Is(callErr, items.ErrRelistRiskVerification):
		return "risk", true
	case mtop.IsSessionExpiredErr(callErr) || mtop.IsMTopTokenExpiredErr(callErr) || errors.Is(callErr, items.ErrRelistSessionExpired):
		return "session", true
	case errors.Is(callErr, items.ErrRelistEditUnsupported):
		return "unsupported", false
	case callErr != nil:
		if status == "write_unknown" || status == "unconfirmed" {
			return status, false
		}
		return "read_error", false
	case persist != nil && status != "restored":
		return "session_changed", false
	}
	return status, false
}

// RunSoldCheck 只从当前用户的实付卖家订单中领取一件，返回是否有任务及本地存储错误。
func (p *ItemPublishPort) RunSoldCheck(ctx context.Context) (bool, error) {
	// job、err 是通过数据库原子领取的单个任务和错误。
	job, err := p.store.NextSaleCheck(ctx, time.Now().Unix())
	if err != nil || job.Sale == "" {
		return false, err
	}
	// status、block 表示观察结果及是否需要停止该账号后续自动操作。
	status, block := p.reviewSale(ctx, job)
	// now、due 是当前时间及允许的下次检查时间，单位秒。
	now, due := time.Now().Unix(), int64(0)
	// 目录与详情可能异步更新。只对未写入的等待和详情冲突保留后续时间点。
	if status == "wait" || status == "status_conflict" {
		due = items.NextSoldCheck(job.Paid, now, job.Step)
		if due != 0 {
			status = "pending"
		} else if status == "wait" {
			status = "no_sale_signal"
		}
	}
	// save、cancel 仅为已领取任务落库留出短暂关闭窗口，不再请求平台。
	save, cancel := context.WithTimeout(context.WithoutCancel(ctx), 4*time.Second)
	defer cancel()
	// rule 表示恢复后原商品仍有启用的付款发货规则和有效动作。
	rule, err := p.store.FinishSaleCheck(save, job, now, status, due, block)
	if err != nil {
		return true, err
	}
	p.logger.Info("售出复查完成", "stage", job.Step+1, "result", status)
	if status == "restored" && !rule {
		p.logger.Warn("已恢复商品缺少启用的付款发货规则，请核对")
	}
	if block {
		p.logger.Warn("售出复查暂停，验证或重新登录账号后请重新开启自动上架")
	}
	return true, nil
}
