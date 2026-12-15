// Package selectionread 编排隔离选品浏览器的账号选择与会话持久化。
package selectionread

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
)

// Session 只暴露本次浏览器所需凭证及带并发检查的写回操作。
type Session interface {
	// CookieHeader 返回用于初始化的账号 Cookie，仅允许进入子进程管道。
	CookieHeader() string
	// StorageState 返回上次完整成功保存的浏览器存储。
	StorageState() json.RawMessage
	// Save 在账号凭证和元数据仍匹配加载快照时保存新状态。
	Save(context.Context, json.RawMessage) (bool, error)
}

// Repository 提供选品使用的账号顺序、归属与短生命周期会话。
type Repository interface {
	// AccountIDs 只返回当前用户拥有的账号标识，保持仓储默认顺序。
	AccountIDs(context.Context, int64) ([]string, error)
	// DisplayOrder 读取用户自定义账号顺序。
	DisplayOrder(context.Context, int64) (string, error)
	// CurrentAccount 读取商品列表、规则与选品共用的当前账号。
	CurrentAccount(context.Context, int64) (string, error)
	// LoadSession 复核用户启用状态及账号归属后加载会话。
	LoadSession(context.Context, string, int64) (Session, error)
}

// Runner 通过标准输入执行隔离读取器，输出仅供本进程解析。
type Runner func(context.Context, []byte) ([]byte, error)

// Execute 根据归属、当前选择与批次固定账号执行读取，完整成功后保存独立浏览器状态。
func Execute(ctx context.Context, store Repository, request map[string]any, owner string, run Runner) ([]byte, error) {
	// uid 是请求所属的本地用户，必须为正整数。
	uid, err := strconv.ParseInt(owner, 10, 64)
	if err != nil || uid < 1 {
		return nil, errors.New("用户无效")
	}
	delete(request, "owner")
	// summaries 只读取无敏感字段的归属账号列表。
	summaries, err := store.AccountIDs(ctx, uid)
	if err != nil || len(summaries) == 0 {
		return nil, errors.New("没有可用账号")
	}
	// order 和 ids 是用户保存的账号展示顺序。
	order, err := store.DisplayOrder(ctx, uid)
	if err != nil {
		return nil, err
	}
	// ids 保存自定义排序中的账号标识。
	var ids []string
	if order != "" && json.Unmarshal([]byte(order), &ids) != nil {
		return nil, errors.New("账号排序无效")
	}
	// owned 与 ordered 只包含当前用户的账号，保存顺序中删除项与重复项被忽略。
	owned := map[string]bool{}
	// ordered 按自定义排序追加新账号，供串行轮询使用。
	ordered := make([]string, 0, len(summaries))
	// account 是当前用户的非敏感账号摘要。
	for _, account := range summaries {
		owned[account] = true
	}
	// id 是自定义排序或默认列表中的账号。
	for _, id := range append(ids, summaries...) {
		if owned[id] {
			ordered = append(ordered, id)
			owned[id] = false
		}
	}
	// first 优先使用跨页面保存的当前账号，失效选择回退排序第一项。
	first, err := store.CurrentAccount(ctx, uid)
	if err != nil {
		return nil, err
	}
	if _, exists := owned[first]; !exists {
		first = ordered[0]
	}
	// requested 是用户提交任务时的明确选择，expected 固定当前任务后续批次。
	requested, _ := request["requested_account"].(string)
	// expected 不受后续账号排序或页面切换影响。
	expected, _ := request["expected_account"].(string)
	if requested != "" && expected != "" && requested != expected {
		return nil, errors.New("ACCOUNT_CHANGED")
	}
	if expected != "" {
		requested = expected
	}
	if requested != "" {
		if _, exists := owned[requested]; !exists {
			return nil, errors.New("ACCOUNT_UNAVAILABLE")
		}
		first = requested
	}
	if request["mode"] == "account_plan" {
		return json.Marshal(struct {
			// Account 是已通过归属校验的当前选择。
			Account string `json:"account"`
			// Payload 只返回非敏感账号标识，规划过程不启动浏览器。
			Payload []string `json:"payload"`
		}{Account: first, Payload: ordered})
	}
	// session 包含该启用用户拥有的账号凭证与上次浏览器存储。
	session, err := store.LoadSession(ctx, first, uid)
	if err != nil || session == nil || strings.TrimSpace(session.CookieHeader()) == "" {
		return nil, errors.New("账号会话不可用")
	}
	request["cookie"], request["account"] = session.CookieHeader(), first
	// 内部状态只通过隔离子进程的标准输入输出传递。
	request["storage_state"] = session.StorageState()
	// input 是本次读取器输入，不能写入日志或临时文件。
	input, err := json.Marshal(request)
	if err != nil {
		return nil, err
	}
	// output 是隔离读取器的结果，可能包含待加密保存的会话。
	output, runErr := run(ctx, input)
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return nil, errors.New("BATCH_TIMEOUT")
	}
	// result 仅保留固定协议字段，避免内部会话传入选品服务或管理页面。
	var result struct {
		// Account 和 Payload 是正常业务结果。
		Account string          `json:"account,omitempty"`
		Payload json.RawMessage `json:"payload,omitempty"`
		// Error 是可安全展示的固定错误码。
		Error string `json:"error,omitempty"`
		// State 只在完整成功读取后写回账号密文。
		State json.RawMessage `json:"_storage_state,omitempty"`
		// SessionSaved 仅报告是否成功保存，不携带凭证。
		SessionSaved bool `json:"session_saved"`
	}
	// decodeErr 检查读取器结果的协议结构。
	if decodeErr := json.Unmarshal(output, &result); decodeErr != nil {
		return nil, errors.New("reader")
	}
	if result.Account != "" && result.Account != first {
		return nil, errors.New("ACCOUNT_CHANGED")
	}
	// status 检查部分读取被中止时的状态，避免覆盖最后正常会话。
	var status struct {
		// Stopped 非空表示平台限制或读取中断。
		Stopped string `json:"stopped"`
	}
	_ = json.Unmarshal(result.Payload, &status)
	if runErr == nil && result.Error == "" && status.Stopped == "" && len(result.State) > 0 && string(result.State) != "null" {
		result.SessionSaved, _ = session.Save(ctx, result.State)
	}
	result.State = nil
	return json.Marshal(result)
}
