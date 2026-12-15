package selectionread

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
)

// accountRepositoryFixture 提供两个归属账号和独立会话，核对账号规划不加载凭证。
type accountRepositoryFixture struct {
	// ids 是当前用户拥有的账号。
	ids []string
	// order 是用户自定义排序。
	order string
	// current 是三个页面共用的已保存选择。
	current string
	// loaded 记录实际加载的账号。
	loaded string
}

// AccountIDs 返回合成归属账号，不访问外部平台。
func (r *accountRepositoryFixture) AccountIDs(context.Context, int64) ([]string, error) {
	return r.ids, nil
}

// DisplayOrder 返回测试指定的排序。
func (r *accountRepositoryFixture) DisplayOrder(context.Context, int64) (string, error) {
	return r.order, nil
}

// CurrentAccount 返回测试指定的当前账号。
func (r *accountRepositoryFixture) CurrentAccount(context.Context, int64) (string, error) {
	return r.current, nil
}

// LoadSession 仅为归属账号返回独立合成 Cookie。
func (r *accountRepositoryFixture) LoadSession(ctx context.Context, id string, owner int64) (Session, error) {
	r.loaded = id
	return accountSessionFixture{id: id}, nil
}

// accountSessionFixture 模拟各账号互相独立的浏览器存储。
type accountSessionFixture struct {
	// id 将凭证与浏览器存储固定到同一个账号。
	id string
}

// CookieHeader 返回合成账号 Cookie。
func (s accountSessionFixture) CookieHeader() string { return "fixture=" + s.id }

// StorageState 返回合成账号存储，以便断言不会跨账号复用。
func (s accountSessionFixture) StorageState() json.RawMessage {
	// state 是仅供内部读取器的合成存储。
	state, _ := json.Marshal(map[string]string{"fixture": s.id})
	return state
}

// Save 表示合成状态已保存，本组用例不写数据库。
func (s accountSessionFixture) Save(context.Context, json.RawMessage) (bool, error) { return true, nil }

// TestAccountPlanAndPinnedReads 验证排序、共享选择、明确选择和任务固定账号。
func TestAccountPlanAndPinnedReads(t *testing.T) {
	// repo 含重复和已删除的排序项，合法账号只出现一次。
	repo := &accountRepositoryFixture{ids: []string{"a", "b", "c"}, order: `["b","deleted","b","a"]`, current: "c"}
	// ctx 属于同步测试，无后台任务。
	ctx := context.Background()
	// run 核对读取器收到同一个账号的 Cookie 和浏览器存储。
	run := func(ctx context.Context, input []byte) ([]byte, error) {
		// request 是不离开本测试的内部输入。
		var request map[string]any
		if err := json.Unmarshal(input, &request); err != nil {
			t.Fatal(err)
		}
		// id 是当前执行账号。
		id := request["account"].(string)
		if request["cookie"] != "fixture="+id || request["storage_state"].(map[string]any)["fixture"] != id {
			t.Fatal("cross-account session")
		}
		return json.Marshal(map[string]any{"account": id, "payload": []any{}})
	}
	// output 检查规划只返回当前账号与自定义顺序。
	output, err := Execute(ctx, repo, map[string]any{"mode": "account_plan"}, "1", nil)
	if err != nil || string(output) != `{"account":"c","payload":["b","a","c"]}` || repo.loaded != "" {
		t.Fatalf("account plan failed: %s %v", output, err)
	}
	// scenarios 覆盖共享选择、明确指定、排序变更后的固定账号及失效回退。
	scenarios := []struct {
		// name 标识本次账号边界。
		name string
		// current 是存储的当前选择。
		current string
		// request 是执行内部输入。
		request map[string]any
		// want 是期望使用的归属账号。
		want string
	}{
		{"shared", "c", map[string]any{}, "c"},
		{"explicit", "c", map[string]any{"requested_account": "a"}, "a"},
		{"pinned", "b", map[string]any{"expected_account": "a"}, "a"},
		{"fallback", "deleted", map[string]any{}, "b"},
	}
	// scenario 逐项核对选择和实际加载的会话。
	for _, scenario := range scenarios {
		t.Run(scenario.name, func(t *testing.T) {
			repo.current = scenario.current
			if _, err := Execute(ctx, repo, scenario.request, "1", run); err != nil || repo.loaded != scenario.want {
				t.Fatalf("incorrect account: %s %v", repo.loaded, err)
			}
		})
	}
}

// TestInvalidAccountNeverLoadsSession 验证外部账号、矛盾的固定选择均不能启动读取器。
func TestInvalidAccountNeverLoadsSession(t *testing.T) {
	// request 中的账号必须属于当前用户，任务固定选择必须一致。
	for _, request := range []map[string]any{
		{"requested_account": "foreign"},
		{"expected_account": "deleted"},
		{"requested_account": "a", "expected_account": "b"},
	} {
		// repo 仅拥有 a 和 b，不能读取其他用户会话。
		repo := &accountRepositoryFixture{ids: []string{"a", "b"}}
		// run 一旦被调用即表明校验边界失败。
		run := func(context.Context, []byte) ([]byte, error) { return nil, errors.New("must not run") }
		if _, err := Execute(context.Background(), repo, request, "1", run); err == nil || repo.loaded != "" {
			t.Fatal("invalid account reached browser")
		}
	}
}
