package refunds

import (
	"encoding/base64"
	"encoding/json"
	"net/url"
	"strings"
)

// HistoryOrderID accepts only an unambiguous order link from a platform seller
// transaction card in the selected account's conversation. Chat text is ignored.
func HistoryOrderID(body map[string]any, chat string) string {
	ids := make(map[string]bool)
	for _, model := range arr(body["userMessageModels"]) {
		m := obj(obj(model)["message"])
		ext := obj(m["extension"])
		if strings.TrimSuffix(str(m["cid"]), "@goofish") != chat || !strings.Contains(str(parseJSON(str(ext["bizTag"]))["taskName"]), "卖家") {
			continue
		}
		collectLinks(ext, ids, 0)
		encoded := str(obj(obj(m["content"])["custom"])["data"])
		if len(encoded) == 0 || len(encoded) > 256*1024 {
			continue
		}
		decoded, err := base64.RawStdEncoding.DecodeString(strings.TrimRight(encoded, "="))
		if err == nil {
			var card map[string]any
			if json.Unmarshal(decoded, &card) == nil {
				collectLinks(card, ids, 0)
			}
		}
	}
	if len(ids) == 1 {
		for id := range ids {
			return id
		}
	}
	return ""
}

func collectLinks(x any, ids map[string]bool, depth int) {
	if depth > 12 {
		return
	}
	switch v := x.(type) {
	case []any:
		for _, child := range v {
			collectLinks(child, ids, depth+1)
		}
	case map[string]any:
		for key, child := range v {
			switch key {
			case "reminderUrl", "targetUrl", "url":
				u, e := url.Parse(str(child))
				if e != nil {
					continue
				}
				qs := u.Query()
				switch {
				case u.Scheme == "fleamarket" && u.Host == "order_detail":
					if id := qs.Get("id"); digits.MatchString(id) {
						ids[id] = true
					}
				case u.Scheme == "fleamarket" && (u.Host == "refund_detail" || u.Host == "adjust_price"):
				case u.Scheme == "https" && (u.Host == "www.goofish.com" || u.Host == "h5.m.goofish.com") && (strings.Contains(strings.ToLower(u.Path), "order") || strings.Contains(strings.ToLower(u.Path), "refund")):
				default:
					continue
				}
				for _, k := range []string{"bizOrderId", "orderId"} {
					if id := qs.Get(k); digits.MatchString(id) {
						ids[id] = true
					}
				}
			default:
				collectLinks(child, ids, depth+1)
			}
		}
	}
}
