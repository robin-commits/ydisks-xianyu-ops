package server

import (
	"bytes"
	"context"
	"io"
	"net"
	"net/http"
	"strconv"
	"time"
	"xianyu-go/internal/auth"
)

// selectionTransport 只连接云安装的本地 Unix 套接字，避免向外部服务发送用户身份。
var selectionTransport = &http.Transport{DisableKeepAlives: true, DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
	return (&net.Dialer{}).DialContext(ctx, "unix", "/run/ydisks-selection/service.sock")
}}

// selection 将已认证用户的选品请求转给本机工作进程，不转发登录 Cookie。
func (s *Server) selection(w http.ResponseWriter, r *http.Request) {
	id := auth.IdentityFromContext(r.Context())
	if id == nil {
		writeErr(w, 401, "请先登录")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	var body io.Reader
	if r.Method == "POST" {
		if r.Header.Get("Content-Type") != "application/json" {
			writeErr(w, 415, "需要 JSON")
			return
		}
		data, readErr := io.ReadAll(http.MaxBytesReader(w, r.Body, 16384))
		if readErr != nil {
			writeErr(w, 400, "请求过大")
			return
		}
		body = bytes.NewReader(data)
	}
	req, err := http.NewRequestWithContext(ctx, r.Method, "http://localhost/selection", body)
	if err != nil {
		writeErr(w, 400, "请求无效")
		return
	}
	req.Header.Set("X-Selection-Owner", strconv.FormatInt(id.UserID, 10))
	resp, err := selectionTransport.RoundTrip(req)
	if err != nil {
		writeErr(w, 503, "选品服务暂不可用")
		return
	}
	defer resp.Body.Close()
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(resp.StatusCode)
	_, _ = io.Copy(w, io.LimitReader(resp.Body, 2<<20))
}
