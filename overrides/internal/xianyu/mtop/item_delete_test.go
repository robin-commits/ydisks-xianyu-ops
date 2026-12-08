package mtop

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"testing"
)

// TestDeleteOffShelfItemChecksRemoteStatus 验证只有已下架商品会向闲鱼提交删除。
func TestDeleteOffShelfItemChecksRemoteStatus(t *testing.T) {
	// status 是闲鱼编辑详情当前返回的状态。
	status := "0"
	// deletes 统计提交平台删除的次数。
	deletes := 0
	// client 用本地 transport 模拟两个平台接口。
	client := &ClientImpl{HTTPClient: &http.Client{Transport: &dispatchTransport{handlers: map[string]http.HandlerFunc{
		"mtop.idle.pc.idleitem.editDetail": func(w http.ResponseWriter, _ *http.Request) {
			_, _ = fmt.Fprintf(w, `{"ret":["SUCCESS::调用成功"],"data":{"itemId":"12345","itemStatus":%q,"quantity":"1"}}`, status)
		},
		"com.taobao.idle.item.delete": func(w http.ResponseWriter, request *http.Request) {
			deletes++
			if request.FormValue("data") != `{"itemId":"12345"}` {
				t.Fatal("删除请求必须使用原商品 ID")
			}
			_, _ = io.WriteString(w, `{"ret":["SUCCESS::调用成功"]}`)
		},
	}}}}
	if _, err := client.DeleteOffShelfItem(context.Background(), itemEditTestCookies, "12345"); !errors.Is(err, ErrItemDeleteRequiresOffShelf) || deletes != 0 {
		t.Fatalf("在售商品应被保护: %d %v", deletes, err)
	}
	status = "-2"
	if _, err := client.DeleteOffShelfItem(context.Background(), itemEditTestCookies, "12345"); err != nil || deletes != 1 {
		t.Fatalf("已下架商品应提交一次删除: %d %v", deletes, err)
	}
}
