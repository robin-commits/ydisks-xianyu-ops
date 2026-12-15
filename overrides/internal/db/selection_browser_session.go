package db

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"time"
)

// selectionBrowserStateKey 将选品专用状态与账号续期快照隔离。
const selectionBrowserStateKey = "selection_browser_state"

// SelectionBrowserSession 仅在选品读取子进程边界传递会话，禁止序列化到管理接口。
type SelectionBrowserSession struct {
	// Cookie 是本批首次初始化浏览器时使用的账号凭证。
	Cookie string `json:"-"`
	// State 是上次完整成功读取后保存的浏览器状态。
	State json.RawMessage `json:"-"`
	// id 和 owner 固定加载时的账号归属，调用方不能改写保存目标。
	id    string
	owner int64
	// rawCookie 和 rawMetadata 是乐观并发比较所用的原始密文。
	rawCookie   string
	rawMetadata string
	// metadata 是已解密的原始元数据，只在本进程中短暂保留。
	metadata string
}

// selectionBrowserRecord 将浏览器状态绑定到当时的账号凭证摘要。
type selectionBrowserRecord struct {
	// CookieHash 用于忽略账号重新登录前保存的过期状态。
	CookieHash string `json:"cookie_hash"`
	// State 包含有作用域的 Cookie 和浏览器存储。
	State json.RawMessage `json:"state"`
	// SavedAt 是最近一次完整成功读取后的保存时间，单位为 Unix 秒。
	SavedAt int64 `json:"saved_at"`
}

// selectionCookieHash 生成内部凭证绑定值，摘要和原值均不进入日志。
func selectionCookieHash(value string) string {
	// digest 绑定整份凭证，防止旧状态覆盖新登录的同名 Cookie。
	digest := sha256.Sum256([]byte(value))
	return hex.EncodeToString(digest[:])
}

// GetSelectionBrowserSessionOwned 验证启用用户及账号归属后，读取选品所需的最小敏感视图。
func (c *Cookies) GetSelectionBrowserSessionOwned(ctx context.Context, id string, owner int64) (*SelectionBrowserSession, error) {
	// err 表示调用方未提供合法的账号归属。
	if err := validateCookieOwnerID(owner); err != nil {
		return nil, err
	}
	// session 保存本次读取快照以及写回时必须匹配的原始密文。
	session := &SelectionBrowserSession{id: id, owner: owner}
	// queryErr 保留数据库故障，账号不存在或停用时返回统一的无记录结果。
	if queryErr := c.DB.QueryRowContext(ctx, `SELECT c.value,COALESCE(c.metadata_json,'') FROM cookies c JOIN users u ON u.id=c.user_id WHERE c.id=? AND c.user_id=? AND u.is_active=1`, id, owner).Scan(&session.rawCookie, &session.rawMetadata); queryErr != nil {
		if errors.Is(queryErr, sql.ErrNoRows) {
			return nil, ErrNotFound
		}
		return nil, queryErr
	}
	// err 表示当前账号会话解密失败，调用方只返回固定错误码。
	var err error
	session.Cookie, err = c.codec.decrypt("cookie", id, session.rawCookie)
	if err != nil {
		return nil, err
	}
	session.metadata, err = c.codec.decrypt(cookieMetadataScope, id, session.rawMetadata)
	if err != nil {
		return nil, err
	}
	// metadata 和 record 只提取选品专用状态，兼容缺失或无法解析的历史元数据。
	var metadata map[string]json.RawMessage
	// record 是选品状态及其凭证绑定摘要。
	var record selectionBrowserRecord
	if json.Unmarshal([]byte(session.metadata), &metadata) == nil && json.Unmarshal(metadata[selectionBrowserStateKey], &record) == nil && record.CookieHash == selectionCookieHash(session.Cookie) && len(record.State) <= 1024*1024 {
		session.State = record.State
	}
	return session, nil
}

// SaveSelectionBrowserSession 只更新仍匹配原始密文和归属的选品状态，旧任务发生冲突时放弃写回。
func (c *Cookies) SaveSelectionBrowserSession(ctx context.Context, session *SelectionBrowserSession, state json.RawMessage) (bool, error) {
	if session == nil || len(state) == 0 || len(state) > 1024*1024 || !json.Valid(state) {
		return false, errors.New("浏览器状态无效")
	}
	// shape 要求状态包含两个数组，拒绝 null 或其他无效 JSON 值。
	var shape struct {
		// Cookies 是按域名和路径保存的浏览器 Cookie。
		Cookies []json.RawMessage `json:"cookies"`
		// Origins 是按来源保存的浏览器存储。
		Origins []json.RawMessage `json:"origins"`
	}
	// shapeErr 表示读取器提交的状态结构不符合 Playwright 格式。
	if shapeErr := json.Unmarshal(state, &shape); shapeErr != nil || shape.Cookies == nil || shape.Origins == nil || len(shape.Cookies) > 512 || len(shape.Origins) > 32 {
		return false, errors.New("浏览器状态无效")
	}
	// metadata 保留账号的其他元数据，无法解析时拒绝覆盖。
	metadata := map[string]json.RawMessage{}
	if strings.TrimSpace(session.metadata) != "" {
		// err 防止无法解析的旧元数据被整个覆盖。
		if err := json.Unmarshal([]byte(session.metadata), &metadata); err != nil || metadata == nil {
			return false, errors.New("账号元数据无效")
		}
	}
	// record 将完整读取后的状态绑定当前账号凭证。
	record, err := json.Marshal(selectionBrowserRecord{CookieHash: selectionCookieHash(session.Cookie), State: state, SavedAt: time.Now().Unix()})
	if err != nil {
		return false, err
	}
	metadata[selectionBrowserStateKey] = record
	// plain 和 encrypted 分别是仅驻留内存的元数据与即将写库的密文。
	plain, err := json.Marshal(metadata)
	if err != nil {
		return false, err
	}
	// encrypted 和 err 是选品元数据密文及加密结果。
	encrypted, err := c.codec.encrypt(cookieMetadataScope, session.id, string(plain))
	if err != nil {
		return false, err
	}
	// result 用原始 Cookie 和元数据密文共同防止重登录、并发续期或旧批次覆盖。
	result, err := c.DB.ExecContext(ctx, `UPDATE cookies SET metadata_json=? WHERE id=? AND user_id=? AND value=? AND COALESCE(metadata_json,'')=? AND EXISTS(SELECT 1 FROM users WHERE id=? AND is_active=1)`, encrypted, session.id, session.owner, session.rawCookie, session.rawMetadata, session.owner)
	if err != nil {
		return false, err
	}
	// changed 为零表示账号或元数据已经更新，本次状态应丢弃。
	changed, err := result.RowsAffected()
	return changed == 1, err
}
