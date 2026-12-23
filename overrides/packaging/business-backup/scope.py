"""Business data only. Keep relational account references, never session storage."""

import json
import re
import urllib.parse

MAIN = "xianyu_data.db"
SELECT = "selection.sqlite"


def fields(block):
    return {t: cs for t, *cs in (line.split() for line in block.strip().splitlines())}


SCOPE = {
    MAIN: fields("""
delivery_templates id user_id name enabled deleted_at created_at updated_at
delivery_template_messages id template_id sort_order content created_at updated_at
automation_rules id user_id cookie_id item_id name trigger_type enabled priority config_json created_at updated_at deleted_at sku_migration_status
automation_rule_actions id rule_id action_type card_id delivery_count message_template delay_seconds config_json enabled sort_order created_at updated_at delivery_template_id
automation_action_template_bindings id action_id variable_key card_id delivery_count created_at updated_at
account_task_settings cookie_id auto_rate_enabled rate_content auto_polish_enabled polish_time last_rate_scan_at last_polish_date last_polish_at created_at updated_at
product_templates id user_id name title description price_cents original_price_cents quantity postage_mode postage_cents category_json image_ids_json specs_json automation_json created_at updated_at
item_greeting_rules id cookie_id name enabled reply_content reply_image_url created_at updated_at library_image_id
item_greeting_rule_items rule_id cookie_id item_id
chat_quick_replies id cookie_id content created_at library_image_id
default_replies cookie_id enabled reply_content reply_image_url reply_once created_at updated_at library_image_id
keywords id cookie_id keyword reply item_id type image_url keyword_expressions match_type library_image_id notify_manual
item_replay id item_id cookie_id reply_content created_at updated_at
orders order_id item_id buyer_id spec_name spec_value quantity amount order_status cookie_id is_bargain version chat_id system_shipped created_at updated_at paid_at shipped_at completed_at buyer_reviewed_at last_review_request_at review_request_count deleted_at
order_automation_guards order_id cookie_id created_at
seller_refunds cookie_id refund_id order_id cents settled_at
automation_runs id rule_id cookie_id item_id order_id buyer_id chat_id trigger_type status sent_count created_at updated_at attempt_count action_cursor action_started
item_info id cookie_id item_id item_title item_description item_category item_price is_multi_spec multi_quantity_delivery created_at updated_at deleted_at platform_off_shelf
item_publish_batches id user_id default_cookie_id status total_count success_count failed_count created_at updated_at
item_publish_batch_rows id batch_id row_no cookie_id title description price original_price quantity postage_mode postage status item_id created_at updated_at failure_kind
verified_item_copy_links user_id source_account source_item target_account target_item
ydisks_sale_policy account owner enabled since blocked
ydisks_sale_hold account item at
ydisks_sale_review account owner item sale paid step due result updated rule_ok
chat_sessions cookie_id chat_id buyer_id item_id item_title last_message_at created_at updated_at
chat_messages id cookie_id chat_id direction sender_id message_type content status sent_at created_at
"""),
    SELECT: fields("""
products uid item body imported collected_at
collection_history uid item at body first_seen current
heat_entities uid item title seller seller_id category available watched
heat_materials uid item price evidence
heat_samples uid item at want_count collect_count browse_count source
heat_tracking uid enabled changed
heat_reviewed uid item at
heat_attempts uid item at state
heat_watch_exclusions uid item reason at
selection_trials uid item target batch source cost_cents
selection_origins uid item source at
selection_removed uid item target batch at
selection_ignored uid item at
listings uid item target batch
ranking uid item sales
sample_duplicates uid item original seen
sample_recent uid item fingerprint checked
sample_status uid seen
sample_collection_counts uid seen homepage candidates details ranked
schedules uid id options enabled
"""),
}
SECRET = re.compile(r"""(?ix)
 (?:\b(?:cookie[s]?|set-cookie|authorization|bearer|bduss|stoken|bdstoken|ptoken|signkey|baiduid|sessionid|session[_-]?key|session[_-]?token|auth[_-]?token|x-api-key|x-csrf-token|api[_-]?key|access[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|_m_h5_tk(?:_enc)?|unb|csg|x5sec|tpass|csrf|auth|password|passwd|token|session|sid|sgcookie|cookie2|_tb_token_|tracknick|t_cookie|login[_-]?token|sso[_-]?ticket)\b["'\s]*[:=])
 |(?:\b(?:bearer|basic)\s+[a-z0-9_./+=\-]{10,})
 |(?:\beyJ[-\w]{5,}\.[\w-]{6,}\.[\w-]{6,})
 |(?:-----BEGIN[^\r\n]{0,50}PRIVATE\sKEY-----|AGE-SECRET-KEY-|\bgh[pousr]_\w{24,}|\bgithub_pat_\w{20,})
 |(?:登录(?:密码|凭据|验证码|口令|密钥)|短信验证码|账号密码|动态验证码)
 |(?:https?://[^\s/@]+:[^\s/@]+@)
 |(?:\b(?:passport\.baidu\.com|login\.taobao\.com|login\.goofish\.com)/)
 """)
MARK = "[已排除敏感内容]"


def sensitive(s):
    for step in range(3):
        if SECRET.search(s):
            return True
        if "%" not in s:
            break
        s = urllib.parse.unquote(s)
    return False


ALLOWED = {
    "body": set(
        "item_id title description price category seller seller_id status price_kind url seller_url images want_count collect_count browse_count detail_checked_at detail_reused file_evidence source".split()
    ),
    "options": set("minimum maximum sort weekdays at scope".split()),
    "config_json": set(
        "allow_all_items custom_variables delay_override spec_name spec_value target_price source pool random ai_ratio ai_style ai_min_chars ai_max_chars ai_prompt delay_jitter_seconds delay_hours delay_minutes max_requests max_times interval_hours after_hours review_delay_hours request_count".split()
    ),
    "category_json": set(
        "id name category_id category_name category_path path attributes properties".split()
    ),
    "specs_json": set(
        "name type value values options specs sku price quantity spec_name spec_value".split()
    ),
    "image_ids_json": set(),
    "automation_json": set(
        "enabled name trigger_type actions action_type message_template delay_seconds priority config_json delivery_template_id custom_variables".split()
    ),
}


def outcol(c):
    return {"cookie_id": "account_ref", "default_cookie_id": "default_account_ref"}.get(
        c, c
    )


def scrub(col, v, stats):
    if v is None or type(v) in (int, float):
        return v
    if not isinstance(v, str):
        raise ValueError("non-text")

    def omit():
        stats[0] += 1
        return MARK

    def walk(x, keys, d=0, variables=False):
        if d > 14:
            return omit()
        if isinstance(x, str):
            return omit() if sensitive(x) else x
        if isinstance(x, list):
            return [walk(y, keys, d + 1, variables) for y in x]
        if not isinstance(x, dict):
            return x
        o = {}
        for k, y in x.items():
            if sensitive(k + "=") or (
                k not in keys and not (variables and re.fullmatch(r"[\w.\-]{1,64}", k))
            ):
                stats[0] += 1
                continue
            o[k] = walk(y, keys, d + 1, variables or k == "custom_variables")
        return o

    if v and col in ALLOWED:
        data = json.loads(v)
        return json.dumps(
            walk(data, ALLOWED[col]), ensure_ascii=False, separators=(",", ":")
        )
    if sensitive(v):
        return omit()
    return v
