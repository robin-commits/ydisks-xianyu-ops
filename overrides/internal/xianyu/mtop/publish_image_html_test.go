package mtop

import (
	"context"
	"fmt"
	"net/http"
	"strings"
	"testing"
)

// TestUploadPublishImageHTML 只模拟图片上传，网页响应不得进入商品发布或透出正文。
func TestUploadPublishImageHTML(t *testing.T) {
	for _, status := range []int{http.StatusOK, http.StatusForbidden} {
		// calls 统计模拟网关收到的请求次数。
		calls := 0
		// transport 模拟带有非公开字段的 HTML。
		transport := &dispatchTransport{handlers: map[string]http.HandlerFunc{
			"_upload": func(w http.ResponseWriter, r *http.Request) {
				calls++
				w.WriteHeader(status)
				fmt.Fprint(w, " \n<!DOCTYPE html><html>private-value</html>")
			},
		}}
		// client 完全使用内存传输。
		client := &ClientImpl{HTTPClient: &http.Client{Transport: transport}}
		_, _, err := client.uploadPublishImage(context.Background(), consignCookies, PublishImage{Data: tinyPNG(t)})
		if calls != 1 || err == nil || !strings.Contains(err.Error(), "图片服务返回网页") || strings.Contains(err.Error(), "private-value") {
			t.Fatalf("异常上传处理不符合预期，响应码 %d", status)
		}
	}
}
