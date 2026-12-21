-- 仅适用于带独立百度发货服务的 SQLite 旧版。部署脚本在同一事务内检查版本和现有开关。
CREATE TABLE IF NOT EXISTS ydisks_sale_policy(
 account TEXT PRIMARY KEY, owner INTEGER NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 since INTEGER NOT NULL, blocked TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS ydisks_sale_review(
 account TEXT NOT NULL, owner INTEGER NOT NULL, item TEXT NOT NULL, sale TEXT NOT NULL,
 paid INTEGER NOT NULL, step INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL,
 result TEXT NOT NULL DEFAULT 'pending', updated INTEGER NOT NULL, rule_ok INTEGER,
 PRIMARY KEY(account,sale));
CREATE INDEX IF NOT EXISTS idx_sale_review_due ON ydisks_sale_review(result,due);
CREATE TABLE IF NOT EXISTS ydisks_sale_hold(
 account TEXT NOT NULL,item TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(account,item));
INSERT OR IGNORE INTO ydisks_sale_policy(account,owner,enabled,since)
 SELECT id,user_id,auto_relist,unixepoch() FROM cookies;
-- 关闭旧的即时提交。原有设置表单只提交用户实际改变的开关。
UPDATE cookies SET auto_relist=0 WHERE auto_relist<>0;
CREATE TRIGGER IF NOT EXISTS ydisks_sale_switch AFTER UPDATE OF auto_relist ON cookies
WHEN NEW.auto_relist=1 OR OLD.auto_relist=0
BEGIN
 INSERT INTO ydisks_sale_policy(account,owner,enabled,since)
 VALUES(NEW.id,NEW.user_id,NEW.auto_relist,unixepoch())
 ON CONFLICT(account) DO UPDATE SET owner=excluded.owner,enabled=excluded.enabled,since=excluded.since,blocked=''
 WHERE owner<>excluded.owner OR enabled<>excluded.enabled OR blocked<>'';
 UPDATE cookies SET auto_relist=0 WHERE id=NEW.id AND auto_relist=1;
END;
CREATE TRIGGER IF NOT EXISTS ydisks_sale_account AFTER INSERT ON cookies
BEGIN
 INSERT OR REPLACE INTO ydisks_sale_policy(account,owner,enabled,since)
 VALUES(NEW.id,NEW.user_id,NEW.auto_relist,unixepoch());
 UPDATE cookies SET auto_relist=0 WHERE id=NEW.id AND auto_relist=1;
END;
CREATE TRIGGER IF NOT EXISTS ydisks_sale_forget AFTER DELETE ON cookies
BEGIN
 DELETE FROM ydisks_sale_policy WHERE account=OLD.id;
 DELETE FROM ydisks_sale_review WHERE account=OLD.id;
 DELETE FROM ydisks_sale_hold WHERE account=OLD.id;
END;
-- 明确下架优先。已有的全量同步保护触发器从非空 deleted_at 恢复，不能把该动作当作手动下架。
CREATE TRIGGER IF NOT EXISTS ydisks_sale_manual AFTER UPDATE OF platform_off_shelf ON item_info
WHEN NEW.platform_off_shelf=1 AND OLD.deleted_at IS NULL AND NEW.deleted_at IS NULL
BEGIN
 INSERT OR REPLACE INTO ydisks_sale_hold(account,item,at) VALUES(NEW.cookie_id,NEW.item_id,unixepoch());
END;
