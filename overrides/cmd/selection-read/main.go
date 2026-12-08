// Command selection-read runs the isolated market reader with the first owned account.
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"io"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"time"
	"xianyu-go/internal/db"
)

// run 校验用户状态与账号归属，把本次读取所需会话仅通过子进程标准输入传递。
func run() error {
	var request map[string]any
	if err := json.NewDecoder(io.LimitReader(os.Stdin, 16384)).Decode(&request); err != nil {
		return err
	}
	owner, _ := request["owner"].(string)
	if len(os.Args) == 2 {
		owner = os.Args[1]
	}
	uid, err := strconv.ParseInt(owner, 10, 64)
	if err != nil || uid < 1 {
		return errors.New("用户无效")
	}
	delete(request, "owner")
	ctx, cancel := context.WithTimeout(context.Background(), 470*time.Second)
	defer cancel()
	conn, err := sql.Open("sqlite", "file:state/data/xianyu_data.db?mode=ro&_pragma=busy_timeout(5000)")
	if err != nil {
		return err
	}
	defer conn.Close()
	var active bool
	if err = conn.QueryRowContext(ctx, "SELECT is_active FROM users WHERE id=?", uid).Scan(&active); err != nil || !active {
		return errors.New("用户不可用")
	}
	store := db.NewStore(conn, db.DialectSQLite)
	summaries, err := store.Cookies.ListSummaries(ctx, uid)
	if err != nil || len(summaries) == 0 {
		return errors.New("没有可用账号")
	}
	order, err := store.UserSettings.GetForUser(ctx, uid, "account_display_order")
	if err != nil {
		return err
	}
	var ids []string
	if order != "" && json.Unmarshal([]byte(order), &ids) != nil {
		return errors.New("账号排序无效")
	}
	first := summaries[0].ID
	owned := map[string]bool{}
	for _, acc := range summaries {
		owned[acc.ID] = true
	}
	for _, id := range ids {
		if owned[id] {
			first = id
			break
		}
	}
	if expected, _ := request["expected_account"].(string); expected != "" && expected != first {
		return errors.New("ACCOUNT_CHANGED")
	}
	cred, err := store.Cookies.GetCookiePlatformRuntimeData(ctx, first)
	if err != nil || cred.UserID != uid || strings.TrimSpace(cred.Value) == "" {
		return errors.New("账号会话不可用")
	}
	request["cookie"] = cred.Value
	request["account"] = first
	input, err := json.Marshal(request)
	if err != nil {
		return err
	}
	child := exec.CommandContext(ctx, "/usr/bin/python3", "-I", "-B", "selection/cli_read.py")
	// 浏览器子进程无需继承服务数据库和加密配置。
	child.Env = []string{"PATH=/usr/bin:/bin", "LANG=C.UTF-8", "TZ=Asia/Shanghai", "HOME=" + os.Getenv("HOME"), "SELECTION_CHROMIUM=" + os.Getenv("SELECTION_CHROMIUM")}
	child.Stdin = strings.NewReader(string(input))
	child.Stdout = os.Stdout
	err = child.Run()
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return errors.New("BATCH_TIMEOUT")
	}
	return err
}
func main() {
	if err := run(); err != nil {
		var child *exec.ExitError
		if !errors.As(err, &child) {
			code := "reader"
			switch err.Error() {
			case "BATCH_TIMEOUT", "ACCOUNT_CHANGED", "用户不可用", "没有可用账号", "账号会话不可用", "账号排序无效":
				code = err.Error()
			}
			_ = json.NewEncoder(os.Stdout).Encode(map[string]string{"error": code})
		}
		os.Exit(1)
	}
}
