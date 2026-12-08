// Package refunds reads seller refund evidence returned by the platform.
package refunds

import (
	"encoding/json"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"xianyu-go/internal/money"
)

type Receipt struct {
	ID        string
	Cents     int64
	SettledAt time.Time
}
type Notice struct {
	ID, Chat string
	SentAt   int64
}

var digits = regexp.MustCompile(`^[0-9]{8,30}$`)
var currency = regexp.MustCompile(`[￥¥]\s*([0-9]+(?:\.[0-9]{1,2})?)(?:[^.0-9]|$)`)

func obj(v any) map[string]any { m, _ := v.(map[string]any); return m }
func str(v any) string         { s, _ := v.(string); return s }
func arr(v any) []any          { a, _ := v.([]any); return a }
func parseJSON(s string) map[string]any {
	var m map[string]any
	_ = json.Unmarshal([]byte(s), &m)
	return m
}

// ParseReceipt accepts a seller's settled refund component bound to this order.
// The transaction amount and requested refund are never used as fallback.
func ParseReceipt(data map[string]any, order string) *Receipt {
	ut := obj(data["utArgs"])
	if data["seller"] != true || str(ut["orderId"]) != order || !strings.Contains(str(ut["orderStatusName"]), "退款成功") {
		return nil
	}
	receipt := Receipt{ID: CaseID(data, order)}
	for _, component := range arr(data["components"]) {
		c := obj(component)
		v := obj(c["data"])
		switch str(c["render"]) {
		case "orderStatusVO":
			st := obj(v["orderStatusInfo"])
			if !strings.Contains(str(st["title"]), "退款") || !strings.Contains(str(st["title"]), "交易关闭") {
				continue
			}
			var description strings.Builder
			for _, part := range arr(st["descRichText"]) {
				description.WriteString(str(obj(part)["text"]))
			}
			desc := description.String()
			if !strings.Contains(desc, "退回") || strings.Contains(desc, "预计") || strings.Contains(desc, "将退") {
				continue
			}
			matches := currency.FindAllStringSubmatch(desc, -1)
			if len(matches) == 1 {
				cents, err := money.ParseOrderAmountCents(matches[0][1])
				if err == nil {
					receipt.Cents = cents
				}
			}
		case "orderInfoVO":
			for _, field := range arr(v["orderInfoList"]) {
				entry := obj(field)
				label := strings.TrimRight(strings.TrimSpace(str(entry["title"])), ":：")
				if label == "交易关闭时间" || label == "交易关闭" {
					receipt.SettledAt, _ = time.ParseInLocation("2006-01-02 15:04:05", str(entry["value"]), time.FixedZone("CST", 8*3600))
				}
			}
		}
	}
	if receipt.ID == "" || receipt.Cents <= 0 || receipt.SettledAt.IsZero() {
		return nil
	}
	return &receipt
}

// Notices recognises platform seller task metadata in history and live IM frames.
// The walker skips message bodies and never treats chat text as a platform event.
func Notices(raw string) []Notice {
	if !strings.Contains(raw, "退款成功") {
		return nil
	}
	var root any
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.UseNumber()
	if dec.Decode(&root) != nil {
		return nil
	}
	var out []Notice
	var walk func(any, int)
	walk = func(n any, depth int) {
		if depth > 14 {
			return
		}
		switch m := n.(type) {
		case []any:
			for _, v := range m {
				walk(v, depth+1)
			}
		case map[string]any:
			ext := obj(m["extension"])
			cid, when := str(m["cid"]), m["createAt"]
			if ext == nil {
				ext = obj(m["10"])
				cid, when = str(m["2"]), m["5"]
			}
			if ext != nil && cid != "" {
				task := str(parseJSON(str(ext["bizTag"]))["taskName"])
				if task != "退款成功_卖家" && task != "退款成功钱款退回_卖家" {
					return
				}
				text := strings.Trim(str(ext["reminderContent"]), "[]【】 ")
				if text != "退款成功，钱款已原路退返" && text != "退款成功" {
					return
				}
				id := str(parseJSON(str(ext["extJson"]))["messageId"])
				if id == "" {
					id = str(m["messageId"])
					if id == "" {
						id = str(m["3"])
					}
				}
				var stamp string
				switch v := when.(type) {
				case json.Number:
					stamp = v.String()
				case string:
					stamp = v
				}
				ms, err := strconv.ParseInt(stamp, 10, 64)
				chat := strings.TrimSuffix(cid, "@goofish")
				if id != "" && len(id) <= 128 && len(chat) <= 128 && ms >= 1000000000000 && ms < 4102444800000 && err == nil {
					out = append(out, Notice{id, chat, ms})
				}
				return
			}
			for k, v := range m {
				if k != "content" && k != "custom" && k != "extension" && k != "extJson" && k != "6" {
					walk(v, depth+1)
				}
			}
		}
	}
	walk(root, 0)
	return out
}

// CaseID extracts the unique official refund link for the seller and requested order.
func CaseID(data map[string]any, order string) string {
	if data["seller"] != true || str(obj(data["utArgs"])["orderId"]) != order || !digits.MatchString(order) {
		return ""
	}
	var refundID string
	for _, b := range arr(obj(data["bottomBarVO"])["buttonList"]) {
		link := str(obj(obj(obj(b)["clickEvent"])["data"])["url"])
		u, err := url.Parse(link)
		if err != nil || u.Scheme != "https" || u.Hostname() != "h5.m.goofish.com" || u.Query().Get("orderId") != order {
			continue
		}
		id := u.Query().Get("refundId")
		if digits.MatchString(id) {
			if refundID != "" && refundID != id {
				return ""
			}
			refundID = id
		}
	}
	return refundID
}
