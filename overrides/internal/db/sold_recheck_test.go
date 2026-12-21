package db

import (
	"context"
	"database/sql"
	"os"
	"testing"
	"time"
)

// TestSaleCheckPolicy 在单一内存库中验证部署、订单领取、人工保护、付款规则和回滚。
func TestSaleCheckPolicy(t *testing.T) {
	// ctx 是测试请求上下文。
	ctx := context.Background()
	// conn、err 是独立的 SQLite 数据库与创建错误。
	conn, err := sql.Open("sqlite", ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetMaxOpenConns(1)
	// store 复用线上领取逻辑。
	store := NewStore(conn, DialectSQLite)
	// exec 遇到执行错误时终止测试。
	exec := func(query string, args ...any) {
		t.Helper()
		// err 记录写入测试数据的错误。
		if _, err := conn.Exec(query, args...); err != nil {
			t.Fatal(err)
		}
	}
	// script 使用交付的安装和回滚脚本，测试真实触发器。
	script := func(name string) {
		t.Helper()
		// raw、err 对应 SQL 脚本原文与读取错误。
		raw, err := os.ReadFile("../../packaging/sold-relist/" + name + ".sql")
		if err != nil {
			t.Fatal(err)
		}
		exec(string(raw))
	}
	// expect 断言数据库当前值。
	expect := func(query string, want int) {
		t.Helper()
		// got 为实际查询结果。
		var got int
		// err 是读取单值发生的错误。
		if err := conn.QueryRow(query).Scan(&got); err != nil || got != want {
			t.Fatalf("%s got %d want %d err %v", query, got, want, err)
		}
	}
	exec(`PRAGMA recursive_triggers=ON;
 CREATE TABLE cookies(id TEXT PRIMARY KEY,user_id INTEGER,auto_relist INTEGER);
 CREATE TABLE cookie_status(cookie_id TEXT,enabled INTEGER);
 CREATE TABLE orders(cookie_id TEXT,item_id TEXT,order_id TEXT,order_status TEXT,paid_at TEXT,deleted_at TEXT);
 CREATE TABLE item_info(cookie_id TEXT,item_id TEXT,platform_off_shelf INTEGER,deleted_at TEXT,updated_at TEXT);
 CREATE TABLE automation_rules(id INTEGER,user_id INTEGER,cookie_id TEXT,item_id TEXT,trigger_type TEXT,deleted_at TEXT,enabled INTEGER);
 CREATE TABLE automation_rule_actions(rule_id INTEGER,enabled INTEGER,action_type TEXT,delivery_template_id INTEGER);
 INSERT INTO cookies VALUES('a',7,1),('b',9,0);
 INSERT INTO cookie_status VALUES ('a',1);
 INSERT INTO item_info VALUES ('a','i',0,NULL,NULL);
 INSERT INTO automation_rules VALUES(1,7,'a','i','order_paid',NULL,1);
 INSERT INTO automation_rule_actions VALUES(1,1,'send_template',31);`)
	script("install")
	expect("select sum(auto_relist) from cookies", 0)
	expect("select sum(enabled) from ydisks_sale_policy", 1)
	// paid 是安装之后的一次新付款。
	paid := time.Now().Unix() + 5
	// add 仅伪造本地实付时间，不接触平台。
	add := func(id string, at int64) {
		exec("INSERT INTO orders VALUES ('a','i',?,'pending_ship',?,NULL)", id, time.Unix(at, 0).UTC().Format(time.RFC3339Nano))
	}
	// claim 要求每次只领取预期的订单。
	claim := func(at int64, id string) SaleCheck {
		t.Helper()
		// job、err 是到期记录及领取错误。
		job, err := store.NextSaleCheck(ctx, at)
		if err != nil || job.Sale != id {
			t.Fatalf("got %+v want %s err %v", job, id, err)
		}
		return job
	}
	add("old", paid-10)
	claim(paid+30, "")
	add("new", paid)
	claim(paid+29, "")
	// job 对应唯一已领取订单。
	job := claim(paid+30, "new")
	claim(paid+31, "")
	if !store.SaleStillEligible(ctx, job, paid+31) {
		t.Fatal("新付款未放行")
	}
	// changes 模拟读取期间资格失效与恢复。
	for _, changes := range [][2]string{
		{"UPDATE orders SET order_status='cancelled'", "UPDATE orders SET order_status='completed'"},
		{"UPDATE cookie_status SET enabled=0", "UPDATE cookie_status SET enabled=1"},
		{"UPDATE cookies SET user_id=8 WHERE id='a'", "UPDATE cookies SET user_id=7 WHERE id='a'"},
		{"UPDATE item_info SET deleted_at='gone'", "UPDATE item_info SET deleted_at=NULL"},
		{"UPDATE cookies SET auto_relist=0 WHERE id='a'", "UPDATE cookies SET auto_relist=1 WHERE id='a'"},
	} {
		exec(changes[0])
		if store.SaleStillEligible(ctx, job, paid+31) {
			t.Fatal(changes[0])
		}
		exec(changes[1])
	}
	expect("select sum(auto_relist) from cookies", 0)
	if !store.SaleStillEligible(ctx, job, paid+31) {
		t.Fatal("开关未恢复")
	}
	if _, err = store.FinishSaleCheck(ctx, job, paid+32, "pending", paid+120, false); err != nil {
		t.Fatal(err)
	}
	claim(paid+119, "")
	job = claim(paid+120, "new")
	if job.Step != 1 {
		t.Fatal(job)
	}
	if _, err = store.FinishSaleCheck(ctx, job, paid+123, "pending", paid+300, false); err != nil {
		t.Fatal(err)
	}
	claim(paid+299, "")
	job = claim(paid+300, "new")
	if job.Step != 2 {
		t.Fatal(job)
	}
	// ok、err 复核原商品的付款规则仍然可用。
	if ok, err := store.FinishSaleCheck(ctx, job, paid+330, "restored", 0, false); err != nil || !ok {
		t.Fatal("发货关联丢失", err)
	}
	claim(paid+331, "")
	add("next", paid+350)
	job = claim(paid+380, "next")
	exec("UPDATE item_info SET platform_off_shelf=1")
	expect("SELECT count(*) FROM ydisks_sale_hold", 1)
	exec("UPDATE ydisks_sale_hold SET at=?", paid+381)
	if store.SaleStillEligible(ctx, job, paid+382) {
		t.Fatal("人工下架仍被放行")
	}
	if _, err = store.FinishSaleCheck(ctx, job, paid+382, "risk", 0, true); err != nil {
		t.Fatal(err)
	}
	add("third", paid+400)
	claim(paid+431, "")
	exec("UPDATE cookies SET auto_relist=1 WHERE id='a'")
	job = claim(paid+432, "third")
	add("fourth", paid+433)
	if store.SaleStillEligible(ctx, job, paid+434) {
		t.Fatal("更新付款未覆盖旧单")
	}
	claim(paid+463, "fourth")
	claim(paid+605, "")
	expect("select count(*) from ydisks_sale_review where result='expired'", 2)
	script("rollback")
	expect("select auto_relist from cookies where id='a'", 1)
	expect("select auto_relist from cookies where id='b'", 0)
}
