package db

import (
	"context"
	"database/sql"
	"errors"
	"testing"
	"time"
	"xianyu-go/internal/refunds"
)

func TestSellerRefundFromHistoryWithoutLocalOrder(t *testing.T) {
	s, done := newTestDB(t)
	defer done()
	_, account := seedAccount(t, s)
	ctx := context.Background()
	at := time.Date(2026, 12, 1, 1, 2, 0, 0, time.UTC)
	if _, err := s.DB.Exec("INSERT INTO seller_refund_cursor(cookie_id) VALUES(?)", account); err != nil {
		t.Fatal(err)
	}
	if _, err := s.DB.Exec("INSERT INTO seller_refund_notices(cookie_id,message_id,chat_id,sent_ms) VALUES(?,?,?,?)", account, "msg", "chat", at.UnixMilli()); err != nil {
		t.Fatal(err)
	}
	n, err := s.NextSellerRefund(ctx, account)
	if err != nil || n.ChatID != "chat" || n.OrderID != "" {
		t.Fatalf("candidate %+v %v", n, err)
	}
	receipt := &refunds.Receipt{ID: "990000000001", Cents: 120, SettledAt: at}
	for i := 0; i < 2; i++ {
		if err := s.RecordNoticeReceipt(ctx, account, "123400000000", n.MessageID, receipt); err != nil {
			t.Fatal(err)
		}
	}
	if _, err = s.NextSellerRefund(ctx, account); !errors.Is(err, sql.ErrNoRows) {
		t.Fatal(err)
	}
	var sum int
	if err = s.DB.QueryRow("SELECT sum(cents) FROM seller_refunds WHERE cookie_id=?", account).Scan(&sum); err != nil || sum != 120 {
		t.Fatal(sum, err)
	}
}
