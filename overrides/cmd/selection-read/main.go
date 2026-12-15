// Command selection-read 组装隔离读取器的数据库、超时与子进程依赖。
package main

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"io"
	"os"
	"os/exec"
	"time"
	"xianyu-go/internal/adapter"
	"xianyu-go/internal/application/selectionread"
	"xianyu-go/internal/db"
)

// run 在受控生命周期内运行选品用例，仅向父服务输出清理后的业务结果。
func run() error {
	// request 是父服务通过标准输入提交的有大小上限的任务。
	var request map[string]any
	// err 表示输入任务无法解析，阻止启动浏览器。
	if err := json.NewDecoder(io.LimitReader(os.Stdin, 16384)).Decode(&request); err != nil {
		return err
	}
	// owner 默认取任务归属，兼容显式用户参数。
	owner, _ := request["owner"].(string)
	if len(os.Args) == 2 {
		owner = os.Args[1]
	}
	// ctx 和 cancel 将浏览器及数据库操作限制在本次请求生命周期内。
	ctx, cancel := context.WithTimeout(context.Background(), 470*time.Second)
	defer cancel()
	// conn 允许将本批浏览器状态加密写回现有账号元数据。
	conn, err := sql.Open("sqlite", "file:state/data/xianyu_data.db?mode=rw&_pragma=busy_timeout(5000)")
	if err != nil {
		return err
	}
	defer conn.Close()
	// result 是已剥离内部浏览器状态的业务响应。
	result, err := selectionread.Execute(ctx, adapter.SelectionReadRepository{Store: db.NewStore(conn, db.DialectSQLite)}, request, owner, runBrowser)
	if err != nil {
		return err
	}
	_, err = os.Stdout.Write(append(result, '\n'))
	return err
}

// runBrowser 仅向浏览器子进程传递所需环境，会话始终通过匿名管道传递。
func runBrowser(ctx context.Context, input []byte) ([]byte, error) {
	// child 由请求超时或 systemd 退出路径终止，不继承数据库加密配置。
	child := exec.CommandContext(ctx, "/usr/bin/python3", "-I", "-B", "selection/cli_read.py")
	child.Env = []string{"PATH=/usr/bin:/bin", "LANG=C.UTF-8", "TZ=Asia/Shanghai", "HOME=" + os.Getenv("HOME"), "SELECTION_CHROMIUM=" + os.Getenv("SELECTION_CHROMIUM")}
	child.Stdin = bytes.NewReader(input)
	return child.Output()
}

// main 将启动失败映射为固定错误码，任何原始异常均不得输出会话。
func main() {
	// err 将启动或执行失败统一转换为安全错误码。
	if err := run(); err != nil {
		// code 是允许传入父服务的稳定错误码。
		code := "reader"
		switch err.Error() {
		case "BATCH_TIMEOUT", "ACCOUNT_CHANGED", "ACCOUNT_UNAVAILABLE", "用户无效", "没有可用账号", "账号会话不可用", "账号排序无效":
			code = err.Error()
		}
		_ = json.NewEncoder(os.Stdout).Encode(map[string]string{"error": code})
		os.Exit(1)
	}
}
