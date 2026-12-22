-- 云端 SQLite 全量同步会先把缺席的原商品写成软删除，再清理它的规则。
-- 已确认属于卖家的发布记录或卖家目录卡片只转为下架保留，不创建商品或恢复已删除记录。
-- 已经下架的商品仍可由卖家明确删除。原有的付款规则保护和手动删除触发器继续独立工作。
CREATE TRIGGER ydisks_published_gap_111
AFTER UPDATE OF deleted_at ON item_info
WHEN OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL
 AND OLD.platform_off_shelf=0 AND NEW.platform_off_shelf=0
 AND NEW.item_id=OLD.item_id AND NEW.cookie_id=OLD.cookie_id AND NEW.item_id<>''
 AND EXISTS (
   SELECT 1 FROM cookies c WHERE c.id=NEW.cookie_id
   AND (
     (CASE WHEN json_valid(OLD.item_detail)
       THEN json_type(OLD.item_detail,'$.item_status')='integer'
        AND json_extract(OLD.item_detail,'$.web_url')='https://www.goofish.com/item?id=' || NEW.item_id
       ELSE 0 END)
     OR EXISTS (
       SELECT 1 FROM item_publish_batch_rows r JOIN item_publish_batches b ON b.id=r.batch_id
       WHERE b.user_id=c.user_id AND r.cookie_id=c.id AND r.item_id=NEW.item_id AND r.status='success'
     )
   )
 )
BEGIN
 UPDATE item_info SET deleted_at=NULL,platform_off_shelf=1
 WHERE id=NEW.id AND cookie_id=NEW.cookie_id AND item_id=NEW.item_id AND deleted_at=NEW.deleted_at;
END;
