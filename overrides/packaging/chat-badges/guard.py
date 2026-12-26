"""为尚未升级可执行文件的 SQLite 实例生成与会话同步相同的保护条件。"""
from pathlib import Path

def trigger():
    source = (Path(__file__).resolve().parents[2] / 'internal/db/chat.go').read_text()
    predicate = source.split('const readBadgeEvidence = `',1)[1].split('`',1)[0]
    fields = ('last_message_at','last_message','unread_count','last_message_at')
    if predicate.count('?') != len(fields):
        raise ValueError('请核对新版会话同步参数')
    predicate = predicate.replace('chat_sessions.', 'NEW.')
    for field in fields:
        predicate = predicate.replace('?', 'NEW.' + field, 1)
    return f"""CREATE TRIGGER ydisks_chat_read_evidence
AFTER UPDATE OF unread_count ON chat_sessions
WHEN NEW.unread_count>0 AND NEW.last_message_at>NEW.messages_cleared_at AND {predicate}
BEGIN
 UPDATE chat_sessions SET unread_count=0
 WHERE cookie_id=NEW.cookie_id AND chat_id=NEW.chat_id;
END;"""

if __name__ == '__main__':
    print(trigger())
