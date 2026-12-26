# 旧版 SQLite 实例的聊天未读修复

新版服务在合并会话和同步摘要时直接检查入站消息的已读状态。旧版服务可用同一判断生成 SQLite 触发器，无需替换正在运行的程序。该触发器只修正会话未读计数，保留所有消息和已读回执。

在本目录运行 `python3 -B test_guard.py` 验证合成数据，再运行 `python3 -B guard.py` 审查生成的 SQL。工具仅读取源码并输出 SQL。旧版数据库应包含 `chat_sessions.messages_cleared_at`、`chat_messages.read_status` 和 `chat_messages.read_at`。先备份，再在目标数据库的事务中执行生成的语句。已存在同名触发器时先检查定义，避免重复安装。

修复在会话同步时生效。新消息、未读买家消息、末条不匹配或历史记录不足的会话保留原有提醒。升级到已内置判断的版本后，可执行 `DROP TRIGGER IF EXISTS ydisks_chat_read_evidence` 移除兼容触发器，不会改变已有聊天记录。
