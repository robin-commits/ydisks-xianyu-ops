package adapter

import (
	"context"
	"errors"
	"testing"

	itemapp "xianyu-go/internal/application/items"
	"xianyu-go/internal/xianyu/mtop"
)

// TestCategorySessionRecovery 只允许同一账号的只读类目匹配在明确失效且续期成功后重试一次。
func TestCategorySessionRecovery(t *testing.T) {
	// expired 模拟发布器收到的会话失效提示。
	expired := &mtop.PublishError{Code: mtop.PublishErrorTokenExpired, Ret: []string{"FAIL_SYS_SESSION_EXPIRED::Session过期"}}
	// tokenExpired 模拟签名令牌失败，不能触发账号级恢复。
	tokenExpired := &mtop.MTopResponseError{Kind: mtop.MTopErrorTokenExpired, Ret: []string{"FAIL_SYS_TOKEN_EXPIRED::令牌失效"}}
	// test 是独立账号和会话对应的恢复场景。
	for _, test := range []struct {
		name            string
		initial         error
		renewed, repeat bool
		calls, restores int
		expected        error
	}{
		{"recovered", expired, true, false, 2, 1, nil},
		{"still expired", expired, true, true, 2, 1, itemapp.ErrCategorySessionExpired},
		{"requires QR", expired, false, false, 1, 1, itemapp.ErrCategorySessionExpired},
		{"token", tokenExpired, false, false, 1, 0, tokenExpired},
		{"no category", mtop.ErrPublishCategoryUnrecognized, false, false, 1, 0, itemapp.ErrCategoryUnrecognized},
	} {
		t.Run(test.name, func(t *testing.T) {
			// store 和 cleanup 用于独立的测试数据库。
			store, cleanup := newAdapterTestStore(t)
			defer cleanup()
			// calls 统计只读类目请求，restores 统计账号恢复。
			calls, restores := 0, 0
			// updated 是本测试的合成续期结果。
			const updated = "unb=1; _m_h5_tk=updated;"
			// client 只提供推荐方法。调用发布接口会令测试失败。
			client := itemPublishClientStub{recommend: func(_ context.Context, value, keyword string) (mtop.PublishCategory, string, error) {
				calls++
				if keyword != "软件" || calls > 1 && value != updated {
					t.Fatal("未重新加载本账号的最新会话或关键词改变")
				}
				if calls == 1 || test.repeat {
					return mtop.PublishCategory{}, "", test.initial
				}
				return mtop.PublishCategory{CatID: "1", CatName: "软件", ChannelCatID: "2"}, "", nil
			}}
			// port 接入与生产相同的凭证锁和会话写回流程。
			port := NewItemPublishPort(store, func() mtop.Client { return client }, nil, nil, func(ctx context.Context, id string, err error) bool {
				restores++
				if id != "cid" || !mtop.IsSessionExpiredErr(err) {
					t.Fatal("错误的续期范围")
				}
				if test.renewed {
					if writeErr := store.Cookies.UpdateValueOwned(ctx, id, updated, 1); writeErr != nil {
						t.Fatal(writeErr)
					}
				}
				return test.renewed
			})
			// result 与 err 是本次推荐的最终结果。
			result, err := port.RecommendCategory(context.Background(), 1, "cid", "软件")
			if !errors.Is(err, test.expected) || calls != test.calls || restores != test.restores || err == nil && result.Category.CatID != "1" {
				t.Fatalf("结果错误 calls=%d restores=%d err=%v", calls, restores, err)
			}
			if _, err = port.RecommendCategory(context.Background(), 2, "cid", "软件"); !errors.Is(err, itemapp.ErrCategoryCredentialChanged) || calls != test.calls || restores != test.restores {
				t.Fatal("跨用户请求没有停止")
			}
		})
	}
}
