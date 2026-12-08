package adapter

import (
	"context"
	"database/sql"
	"errors"
	"log/slog"
	"time"
	"xianyu-go/internal/account"
	"xianyu-go/internal/db"
	"xianyu-go/internal/refunds"
	"xianyu-go/internal/xianyu/cookierefresh"
	"xianyu-go/internal/xianyu/mtop"
)

type refundDetails interface {
	FetchSellerRefund(context.Context, string, string, string) (*refunds.Receipt, error)
	FetchOrderDetail(context.Context, string, string) (*mtop.OrderDetailResult, error)
}

// Each enabled account processes at most one candidate per tick through the shared
// background pacer. A missing local order may request one 40-message history page,
// then only the unique linked order and one refund detail. A session, risk or exhausted token error suspends the account.
func (w *SellerRefundWorker) reconcile(ctx context.Context, account string, fetch refundDetails) error {
	if err := w.store.CaptureSellerRefunds(ctx, account); err != nil {
		return err
	}
	if !w.store.Cookies.GetStatus(ctx, account) {
		return nil
	}
	n, err := w.store.NextSellerRefund(ctx, account)
	if errors.Is(err, sql.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	creds, err := w.store.Cookies.GetCookieRuntimeData(ctx, account)
	if err != nil {
		return err
	}
	req := mtop.WithBackgroundPacing(ctx)
	if snap, ok := cookierefresh.SnapshotFromMetadataOK(creds.MetadataJSON); ok {
		req, _ = mtop.WithCookieSnapshot(req, snap)
	} else {
		req, _ = mtop.WithFlatCookieSession(req, creds.Value)
	}
	if n.OrderID == "" && w.manager != nil {
		sender, online := w.manager.GetInstance(account)
		if online {
			if reader, ok := sender.(interface {
				FetchChatHistory(context.Context, string, int64, int) (map[string]any, string, error)
			}); ok {
				body, _, historyErr := reader.FetchChatHistory(ctx, n.ChatID, 0, 40)
				if historyErr != nil {
					return historyErr
				}
				n.OrderID = refunds.HistoryOrderID(body, n.ChatID)
			}
		}
	}
	if n.OrderID == "" {
		return w.deferNotice(ctx, account, n)
	}
	res, err := fetch.FetchOrderDetail(req, creds.Value, n.OrderID)
	// A successful trade can also have a settled refund. Follow only the case
	// explicitly linked by the seller order. One notice triggers at most one case read.
	if err == nil && res != nil && res.RefundID != "" {
		var settled *refunds.Receipt
		settled, err = fetch.FetchSellerRefund(req, creds.Value, n.OrderID, res.RefundID)
		if settled != nil {
			res.Refund = settled
		}
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if mtop.IsSessionExpiredErr(err) || mtop.IsRiskVerificationErr(err) || mtop.IsMTopTokenExpiredErr(err) {
		_, saveErr := w.store.DB.ExecContext(ctx, "UPDATE seller_refund_cursor SET suspended=1 WHERE cookie_id=?", account)
		return errors.Join(err, saveErr)
	}
	if err == nil && res != nil && res.Refund != nil {
		if saveErr := w.store.RecordNoticeReceipt(ctx, account, n.OrderID, n.MessageID, res.Refund); saveErr != nil {
			return saveErr
		}
	}
	return errors.Join(err, w.deferNotice(ctx, account, n))
}
func (w *SellerRefundWorker) deferNotice(ctx context.Context, account string, n db.PendingSellerRefund) error {
	_, saveErr := w.store.DB.ExecContext(ctx, `UPDATE seller_refund_notices SET attempts=attempts+1,retry_at=? WHERE cookie_id=? AND message_id=? AND receipt_id=''`, time.Now().Add(time.Duration(n.Attempts+1)*time.Hour).Unix(), account, n.MessageID)
	return saveErr
}

// SellerRefundWorker reads local refund notices independently of IM reconnection.
type SellerRefundWorker struct {
	store   *db.Store
	logger  *slog.Logger
	done    chan struct{}
	client  refundDetails
	manager *account.Manager
}

func NewSellerRefundWorker(store *db.Store, logger *slog.Logger, manager *account.Manager) *SellerRefundWorker {
	return &SellerRefundWorker{store, logger, make(chan struct{}), mtop.NewClient(), manager}
}
func (w *SellerRefundWorker) Start(ctx context.Context) error {
	go func() {
		defer close(w.done)
		ticker := time.NewTicker(30 * time.Second)
		defer ticker.Stop()
		for {
			if err := w.poll(ctx); err != nil && ctx.Err() == nil {
				w.logger.Warn("读取退款账号失败", "err", err)
			}
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
			}
		}
	}()
	return nil
}
func (w *SellerRefundWorker) Wait(ctx context.Context) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-w.done:
		return nil
	}
}
func (w *SellerRefundWorker) poll(ctx context.Context) error {
	rows, err := w.store.DB.QueryContext(ctx, "SELECT id FROM cookies ORDER BY id")
	if err != nil {
		return err
	}
	var accounts []string
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			rows.Close()
			return err
		}
		accounts = append(accounts, id)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return err
	}
	for _, account := range accounts {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		req, stop := context.WithTimeout(ctx, 25*time.Second)
		err := w.reconcile(req, account, w.client)
		stop()
		if err != nil && ctx.Err() == nil {
			w.logger.Warn("退款核对未完成", "err", err)
		}
	}
	return nil
}
