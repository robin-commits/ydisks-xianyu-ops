// Command sold-relist 为旧版 SQLite 云服务提供单进程的售出复查。未安装配套策略表时拒绝运行。
package main

import (
	"context"
	"database/sql"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"
	"xianyu-go/internal/adapter"
	"xianyu-go/internal/db"
)

// main 由 systemd 管理单实例。信号取消当前请求，主循环同步等待落库后再关闭数据库。
func main() {
	// ctx、stop 在退出时终止计时、平台请求和数据库操作。
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	// conn、err 只允许打开现存 SQLite 文件，禁止隐式创建数据库。
	conn, err := sql.Open("sqlite", "file:state/data/xianyu_data.db?mode=rw&_pragma=busy_timeout(3000)&_pragma=foreign_keys(1)")
	if err != nil {
		os.Exit(1)
	}
	defer conn.Close()
	conn.SetMaxOpenConns(2)
	// port 复用既有平台适配器，不启动消息、自动发货或登录流程。
	port := adapter.NewItemPublishPort(db.NewStore(conn, db.DialectSQLite), nil, slog.Default(), nil, nil)
	// tick 只检查本机数据。没有新付款时不请求闲鱼。
	tick := time.NewTicker(3 * time.Second)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
			if _, err = port.RunSoldCheck(ctx); err != nil && ctx.Err() == nil {
				slog.Error("售出复查数据库不可用")
			}
		}
	}
}
