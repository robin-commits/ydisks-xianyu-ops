-- 停止复查进程后运行，恢复最新开关。保留处理记录用于核验。
DROP TRIGGER IF EXISTS ydisks_sale_switch;
DROP TRIGGER IF EXISTS ydisks_sale_account;
DROP TRIGGER IF EXISTS ydisks_sale_forget;
DROP TRIGGER IF EXISTS ydisks_sale_manual;
UPDATE cookies AS c SET auto_relist=(SELECT enabled FROM ydisks_sale_policy WHERE account=c.id AND owner=c.user_id)
 WHERE EXISTS(SELECT 1 FROM ydisks_sale_policy WHERE account=c.id AND owner=c.user_id);
DROP TABLE ydisks_sale_policy;
