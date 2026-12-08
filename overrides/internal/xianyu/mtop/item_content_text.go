package mtop

import (
	"encoding/json"
	"strings"
	"xianyu-go/internal/itemcontent"
)

// updateSellerText 保留平台原来的标题分离方式，同时更新同一文案的纯文本和富文本表示。
func updateSellerText(fields map[string]any, before, after itemcontent.Fields) error {
	embedded := fields["titleDescSeparate"] == false || strings.EqualFold(mtopString(fields["titleDescSeparate"]), "false")
	desc := after.Description
	if embedded {
		desc = after.Title + "\n" + desc
	}
	fields["title"], fields["desc"], fields["wlDescription"] = after.Title, desc, after.Title+desc
	raw := fields["richTextDesc"]
	if raw == nil || raw == "" || (before.Description == after.Description && !embedded) {
		return nil
	}
	document, _ := raw.(map[string]any)
	encoded, isString := raw.(string)
	if isString {
		if err := json.Unmarshal([]byte(encoded), &document); err != nil {
			return ErrItemEditDetailUnusable
		}
	}
	if document == nil {
		return ErrItemEditDetailUnusable
	}
	old, ok := document["children"].([]any)
	if !ok {
		return ErrItemEditDetailUnusable
	}
	if before.Description == after.Description && len(old) > 0 {
		children, _ := mapFromAny(old[0])["children"].([]any)
		if len(children) != 1 || mapFromAny(children[0])["type"] != "Text" {
			return ErrItemEditDetailUnusable
		}
		mapFromAny(children[0])["text"] = after.Title
	} else {
		// 对可无损更新的纯文本段落保留样式。遇到图文、链接或多个样式区段，交给原生编辑器。
		for _, entry := range old {
			block := mapFromAny(entry)
			spans, _ := block["children"].([]any)
			if block["type"] != "Element" || len(spans) != 1 || mapFromAny(spans[0])["type"] != "Text" {
				return ErrItemEditDetailUnusable
			}
		}
		lines := strings.Split(desc, "\n")
		blocks := make([]any, 0, len(lines))
		for i, line := range lines {
			block := map[string]any{"type": "Element", "properties": map[string]any{}}
			span := map[string]any{"type": "Text", "properties": map[string]any{}}
			if i < len(old) {
				block = mapFromAny(old[i])
				span = mapFromAny(block["children"].([]any)[0])
			}
			span["text"] = line
			block["children"] = []any{span}
			blocks = append(blocks, block)
		}
		document["children"] = blocks
	}
	if isString {
		encoded, err := json.Marshal(document)
		if err != nil {
			return err
		}
		fields["richTextDesc"] = string(encoded)
	} else {
		fields["richTextDesc"] = document
	}
	return nil
}
