-- +goose Up
CREATE TABLE seller_refund_notices (
 cookie_id VARCHAR(255) NOT NULL REFERENCES cookies(id) ON DELETE CASCADE,
 message_id VARCHAR(128) NOT NULL, chat_id VARCHAR(128) NOT NULL,
 sent_ms BIGINT NOT NULL, retry_at BIGINT NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
 receipt_id VARCHAR(64) NOT NULL DEFAULT '',
 PRIMARY KEY(cookie_id,message_id)
);
CREATE INDEX idx_seller_refund_inbox ON seller_refund_notices(cookie_id,receipt_id,retry_at);
CREATE TABLE seller_refunds (
 cookie_id VARCHAR(255) NOT NULL REFERENCES cookies(id) ON DELETE CASCADE,
 refund_id VARCHAR(64) NOT NULL, order_id VARCHAR(64) NOT NULL, cents BIGINT NOT NULL, settled_at TIMESTAMP NOT NULL,
 PRIMARY KEY(cookie_id,refund_id)
);
CREATE INDEX idx_seller_refunds_date ON seller_refunds(cookie_id,settled_at);
CREATE TABLE seller_refund_cursor (
 cookie_id VARCHAR(255) PRIMARY KEY REFERENCES cookies(id) ON DELETE CASCADE,
 frame_id BIGINT NOT NULL DEFAULT 0, suspended INTEGER NOT NULL DEFAULT 0
);
-- +goose Down
DROP TABLE seller_refund_cursor;
DROP TABLE seller_refunds;
DROP TABLE seller_refund_notices;
