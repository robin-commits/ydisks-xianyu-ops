package db

import (
	"context"
	"database/sql"
	"errors"
)

// SaleCheck 标识一次有上限的售出复查。时间均为 Unix 秒。
type SaleCheck struct {
	// Owner 是该账号当前的本地归属。
	Owner int64
	// Account、Item、Sale 分别用于复核卖家、商品和付款订单，不能写入公开日志。
	Account, Item, Sale string
	// Paid 是付款时间，Step 是已完成的只读检查次数。
	Paid int64
	Step int
}

// saleEligible 只信同账号自己商品的真实付款。重新开启开关不补处理旧单，已有更新订单则交给最新一单。
const saleEligible = `
 FROM orders o JOIN cookies c ON c.id=o.cookie_id
 JOIN ydisks_sale_policy p ON p.account=c.id AND p.owner=c.user_id
 JOIN item_info i ON i.cookie_id=c.id AND i.item_id=o.item_id AND i.deleted_at IS NULL
 JOIN cookie_status s ON s.cookie_id=c.id
 WHERE p.enabled=1 AND p.blocked='' AND c.auto_relist=0 AND s.enabled=1
 AND o.deleted_at IS NULL AND o.order_status IN ('pending_ship','shipped','completed')
 AND o.order_id<>'' AND o.item_id<>'' AND unixepoch(o.paid_at)>p.since
 AND unixepoch(o.paid_at) BETWEEN ?1-360 AND ?1-30
 AND NOT EXISTS(SELECT 1 FROM ydisks_sale_hold h WHERE h.account=c.id AND h.item=o.item_id AND h.at>=unixepoch(o.paid_at))
 AND NOT EXISTS(SELECT 1 FROM orders n WHERE n.cookie_id=c.id AND n.item_id=o.item_id
    AND n.order_id<>o.order_id AND n.deleted_at IS NULL AND unixepoch(n.paid_at)>=unixepoch(o.paid_at))`

// NextSaleCheck 每次只领取一个商品，先用持久状态防止重复进程或崩溃后重放。网络调用不占用事务。
func (s *Store) NextSaleCheck(ctx context.Context, now int64) (SaleCheck, error) {
	// job 是当前时间到期的下一条记录。
	var job SaleCheck
	// due 预查使用只读连接。没有新付款或到期任务时不申请 SQLite 写锁。
	var due bool
	// err 保存读取到期状态的错误，不能默认视为有任务。
	if err := s.DB.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM ydisks_sale_review WHERE result='pending' AND due<=?1)
 OR EXISTS(SELECT 1 FROM ydisks_sale_review WHERE result='checking' AND updated<?1-120)
 OR EXISTS(SELECT 1`+saleEligible+` AND NOT EXISTS(SELECT 1 FROM ydisks_sale_review r WHERE r.account=c.id AND r.sale=o.order_id))`, now).Scan(&due); err != nil || !due {
		return job, err
	}
	// tx、err 让领取和旧任务清理原子完成。
	tx, err := s.DB.BeginTx(ctx, nil)
	if err != nil {
		return job, err
	}
	defer tx.Rollback()
	if _, err = tx.ExecContext(ctx, `INSERT OR IGNORE INTO ydisks_sale_review(account,owner,item,sale,paid,due,updated)
 SELECT c.id,c.user_id,o.item_id,o.order_id,unixepoch(o.paid_at),unixepoch(o.paid_at)+30,?1`+saleEligible+
		` AND NOT EXISTS(SELECT 1 FROM ydisks_sale_review r WHERE r.account=c.id AND r.sale=o.order_id)`, now); err != nil {
		return job, err
	}
	if _, err = tx.ExecContext(ctx, `UPDATE ydisks_sale_review SET result='expired',updated=?1 WHERE (result='pending' AND paid<?1-360) OR (result='checking' AND updated<?1-120)`, now); err != nil {
		return job, err
	}
	err = tx.QueryRowContext(ctx, `UPDATE ydisks_sale_review SET result='checking',updated=?1 WHERE rowid=(
 SELECT rowid FROM ydisks_sale_review WHERE result='pending' AND due<=?1 ORDER BY due,rowid LIMIT 1)
 RETURNING account,owner,item,sale,paid,step`, now).Scan(&job.Account, &job.Owner, &job.Item, &job.Sale, &job.Paid, &job.Step)
	if err != nil && !errors.Is(err, sql.ErrNoRows) {
		return SaleCheck{}, err
	}
	return job, tx.Commit()
}

// SaleStillEligible 在读取前、写入前和写后落库前核对账号开关、订单状态、手动下架和归属。
func (s *Store) SaleStillEligible(ctx context.Context, j SaleCheck, now int64) bool {
	// ok 只有全部约束同时成立才允许继续。
	var ok int
	return s.DB.QueryRowContext(ctx, `SELECT 1`+saleEligible+` AND c.id=?2 AND c.user_id=?3 AND o.item_id=?4
 AND o.order_id=?5 AND unixepoch(o.paid_at)=?6 AND EXISTS(SELECT 1 FROM ydisks_sale_review
 WHERE account=?2 AND owner=?3 AND item=?4 AND sale=?5 AND result='checking' AND step=?7)`,
		now, j.Account, j.Owner, j.Item, j.Sale, j.Paid, j.Step).Scan(&ok) == nil
}

// FinishSaleCheck 仅对未发写请求的等待状态排下次检查，成功后按同一商品核对已启用的付款发货动作。
func (s *Store) FinishSaleCheck(ctx context.Context, j SaleCheck, now int64, result string, due int64, block bool) (bool, error) {
	// tx、err 把平台回执、本地展示与发货核验放入同一事务。
	tx, err := s.DB.BeginTx(ctx, nil)
	if err != nil {
		return false, err
	}
	defer tx.Rollback()
	// rule 为空表示未发生实际恢复，不能据此判定缺规则。
	var rule sql.NullBool
	if result == "restored" {
		if _, err = tx.ExecContext(ctx, `UPDATE item_info SET platform_off_shelf=0,updated_at=CURRENT_TIMESTAMP
  WHERE cookie_id=?1 AND item_id=?2 AND deleted_at IS NULL AND platform_off_shelf=1
  AND EXISTS(SELECT 1 FROM cookies WHERE id=?1 AND user_id=?3)
  AND NOT EXISTS(SELECT 1 FROM ydisks_sale_hold WHERE account=?1 AND item=?2 AND at>=?4)`, j.Account, j.Item, j.Owner, j.Paid); err != nil {
			return false, err
		}
		if err = tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1 FROM automation_rules r JOIN automation_rule_actions a ON a.rule_id=r.id
  WHERE r.cookie_id=? AND r.item_id=? AND r.user_id=? AND r.trigger_type='order_paid' AND r.deleted_at IS NULL AND r.enabled=1 AND a.enabled=1 AND a.action_type='send_template' AND a.delivery_template_id IS NOT NULL)`, j.Account, j.Item, j.Owner).Scan(&rule); err != nil {
			return false, err
		}
	}
	if block {
		if _, err = tx.ExecContext(ctx, `UPDATE ydisks_sale_policy SET blocked=? WHERE account=? AND owner=?`, result, j.Account, j.Owner); err != nil {
			return false, err
		}
	}
	// changed 是本次领取对应的唯一状态迁移。
	changed, err := tx.ExecContext(ctx, `UPDATE ydisks_sale_review SET result=?,updated=?,due=?,rule_ok=?,step=step+1
 WHERE account=? AND sale=? AND owner=? AND item=? AND step=? AND result='checking'`, result, now, due, rule, j.Account, j.Sale, j.Owner, j.Item, j.Step)
	if err != nil {
		return false, err
	}
	// n 必须恰好为一，旧批次不能覆盖新记录。
	if n, e := changed.RowsAffected(); e != nil || n != 1 {
		return false, errors.New("复查记录已变化")
	}
	return rule.Bool, tx.Commit()
}
