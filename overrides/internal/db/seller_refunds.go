package db

import (
	"context"
	"database/sql"
	"errors"
	"time"
	"xianyu-go/internal/refunds"
)

// CaptureSellerRefunds advances a per-account watermark atomically with notice inserts.
// Replayed history uses the platform message ID and original timestamp.
func (s *Store) CaptureSellerRefunds(ctx context.Context, account string) error {
	var cursor, high int64
	err := s.DB.QueryRowContext(ctx, "SELECT frame_id FROM seller_refund_cursor WHERE cookie_id=?", account).Scan(&cursor)
	if err != nil && !errors.Is(err, sql.ErrNoRows) {
		return err
	}
	if err = s.DB.QueryRowContext(ctx, "SELECT COALESCE(MAX(id),0) FROM ws_messages WHERE cookie_id=?", account).Scan(&high); err != nil {
		return err
	}
	if high <= cursor {
		return nil
	}
	rows, err := s.DB.QueryContext(ctx, `SELECT id,parsed_json FROM ws_messages WHERE cookie_id=? AND direction='in' AND id>? AND id<=? AND parsed_json LIKE '%退款成功%' ORDER BY id LIMIT 32`, account, cursor, high)
	if err != nil {
		return err
	}
	var list []refunds.Notice
	count := 0
	for rows.Next() {
		var raw string
		if err = rows.Scan(&cursor, &raw); err != nil {
			rows.Close()
			return err
		}
		count++
		list = append(list, refunds.Notices(raw)...)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return err
	}
	tx, err := s.DB.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	ins := DialectInsertIgnorePrefix(s.Dialect) + " INTO seller_refund_notices(cookie_id,message_id,chat_id,sent_ms) VALUES(?,?,?,?)" + DialectInsertIgnore(s.Dialect, []string{"cookie_id", "message_id"})
	for _, n := range list {
		if _, err = tx.ExecContext(ctx, ins, account, n.ID, n.Chat, n.SentAt); err != nil {
			return err
		}
	}
	if count < 32 {
		cursor = high
	}
	_, err = tx.ExecContext(ctx, "INSERT INTO seller_refund_cursor(cookie_id,frame_id) VALUES(?,?)"+DialectUpsert(s.Dialect, []string{"cookie_id"}, map[string]string{"frame_id": "EXCLUDED.frame_id"}), account, cursor)
	if err != nil {
		return err
	}
	return tx.Commit()
}

type PendingSellerRefund struct {
	MessageID, OrderID, ChatID string
	SentMS                     int64
	Attempts                   int
}

func (s *Store) NextSellerRefund(ctx context.Context, account string) (PendingSellerRefund, error) {
	var n PendingSellerRefund
	err := s.DB.QueryRowContext(ctx, `SELECT n.message_id,CASE WHEN COUNT(o.order_id)=1 THEN MIN(o.order_id) ELSE '' END,n.sent_ms,n.attempts,n.chat_id FROM seller_refund_notices n
 JOIN seller_refund_cursor c ON c.cookie_id=n.cookie_id AND c.suspended=0
 LEFT JOIN orders o ON o.cookie_id=n.cookie_id AND o.chat_id=n.chat_id 
 WHERE n.cookie_id=? AND n.receipt_id='' AND n.retry_at<=? AND n.attempts<3
 GROUP BY n.message_id,n.sent_ms,n.attempts,n.chat_id ORDER BY n.sent_ms DESC LIMIT 1`, account, time.Now().Unix()).Scan(&n.MessageID, &n.OrderID, &n.SentMS, &n.Attempts, &n.ChatID)
	return n, err
}

func (s *Store) RecordSellerRefund(ctx context.Context, account, order string, r *refunds.Receipt) error {
	return s.recordSellerRefund(ctx, account, order, r, "")
}

func (s *Store) RecordNoticeReceipt(ctx context.Context, account, order, message string, r *refunds.Receipt) error {
	return s.recordSellerRefund(ctx, account, order, r, message)
}

func (s *Store) recordSellerRefund(ctx context.Context, account, order string, r *refunds.Receipt, message string) error {
	tx, err := s.DB.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	// Any matching notification must agree on the account, unique order in the chat and settlement time.
	stamp := r.SettledAt.UnixMilli()
	_, err = tx.ExecContext(ctx, DialectInsertIgnorePrefix(s.Dialect)+` INTO seller_refunds(cookie_id,refund_id,order_id,cents,settled_at) VALUES(?,?,?,?,?)`+DialectInsertIgnore(s.Dialect, []string{"cookie_id", "refund_id"}), account, r.ID, order, r.Cents, r.SettledAt.UTC().Format("2006-01-02 15:04:05"))
	if err != nil {
		return err
	}
	_, err = tx.ExecContext(ctx, `UPDATE seller_refund_notices SET receipt_id=? WHERE cookie_id=? AND receipt_id='' AND sent_ms BETWEEN ? AND ?
 AND (message_id=? OR chat_id IN (SELECT chat_id FROM orders WHERE cookie_id=? AND chat_id<>'' GROUP BY chat_id HAVING COUNT(*)=1 AND MIN(order_id)=?))`, r.ID, account, stamp-900000, stamp+900000, message, account, order)
	if err != nil {
		return err
	}
	return tx.Commit()
}
