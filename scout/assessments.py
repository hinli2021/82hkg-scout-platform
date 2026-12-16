"""Specialty badges and other leader-defined assessment items.

The daily memory game already ships an illustrated list of proficiency badges.
This module turns that read-only learning catalogue into a separate, persistent
assessment track. Its progress is deliberately kept out of the existing
progressive-award ladder and its points counters.
"""
from __future__ import annotations

import json
import re

from .daily import MEMORY_BADGES
from .util import new_id, now_iso

CATEGORIES = {"specialty", "other"}
ITEM_STATUSES = {"draft", "published", "archived"}
MAX_CRITERIA = 30
MAX_CRITERION_LENGTH = 240
MAX_TEXT_LENGTH = 2000


def _json_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def criteria_for(item: dict) -> list[dict]:
    """Return a clean, stable-ID checklist, accepting legacy plain strings."""
    out = []
    for index, raw in enumerate(_json_list(item.get("criteria_json")), start=1):
        if isinstance(raw, str):
            zh, en, criterion_id = raw.strip(), raw.strip(), f"c{index}"
        elif isinstance(raw, dict):
            zh = str(raw.get("zh") or raw.get("title_zh") or "").strip()
            en = str(raw.get("en") or raw.get("title_en") or zh).strip()
            criterion_id = str(raw.get("id") or f"c{index}").strip()
        else:
            continue
        if zh:
            out.append({"id": criterion_id, "zh": zh, "en": en or zh})
    return out[:MAX_CRITERIA]


# Built-in items that ship with the code instead of waiting for a leader to
# type them in. They seed conflict-safely on first catalogue load, and a
# leader's later edits always win (the seed never overwrites).
BUILT_IN_OTHER_ITEMS = [
    {
        "id": "child-protection-comic",
        "category": "other",
        "title_zh": "保護兒童章",
        "title_en": "Child Protection Badge",
        "group_zh": "積極公民獎章系列",
        "group_en": "Active Citizen Badge Series",
        "description_zh": ("細心閱讀33頁投影片，寫6句「情境＋自我保護」句子，"
                           "用Gemini生成漫畫，上載成品等領袖批核。"),
        "description_en": ("Read the33 slides, write6 situation + self-protection sentences, "
                           "turn them into a comic with Gemini, and upload it for a "
                           "leader's approval."),
        "emoji": "🛡️",
        "criteria_json": [
            {"id": "c1", "zh": "已細心閱讀全部33頁保護兒童投影片",
             "en": "Read all33 child-protection slides carefully"},
            {"id": "c2", "zh": "已寫好6句「情境＋點樣保護自己」句子",
             "en": "Wrote6 sentences: a situation + how you protect yourself"},
            {"id": "c3", "zh": "已用Gemini生成漫畫並上載成品",
             "en": "Made the comic with Gemini and uploaded it"},
        ],
        "order_index": 1,
        "status": "published",
    },
]

# Items whose submission lives on a purpose-built task page (file upload and
# all) instead of the generic checklist form in the assessment list.
TASK_PAGE_ENDPOINTS = {
    "child-protection-comic": "scout_routes.child_protection_task",
}


def task_endpoint(item_id) -> str | None:
    """The task-page endpoint for an item, or None for ordinary checklists."""
    return TASK_PAGE_ENDPOINTS.get(str(item_id or ""))


def _seed_catalog(st) -> list[dict]:
    """Add missing official catalogue entries, never overwrite leader edits.

    Exception: the code-shipped BUILT_IN_OTHER_ITEMS copy is owned by this file
    (the task page hard-codes matching wording), so when a stored row differs
    on those fields we refresh them — wording changes reach deployed databases
    on the next boot instead of leaving stale text behind.
    """
    rows = st.list("assessment_items")
    existing_ids = {str(row.get("id") or "") for row in rows}
    now = now_iso()
    missing = []
    refresh = []
    owned_fields = ("title_zh", "title_en", "group_zh", "group_en",
                    "description_zh", "description_en", "emoji",
                    "criteria_json", "status", "order_index")
    for item in BUILT_IN_OTHER_ITEMS:
        if item["id"] in existing_ids:
            existing = next(r for r in rows if str(r.get("id")) == item["id"])
            changed = {k: item[k] for k in owned_fields if existing.get(k) != item.get(k)}
            if changed:
                refresh.append({**existing, **changed, "updated_at": now})
            continue
        missing.append({**item, "art": "", "created_at": now, "updated_at": now})
    for index, badge in enumerate(MEMORY_BADGES, start=1):
        item_id = f"specialty-{badge['id']}"
        if item_id in existing_ids:
            continue
        missing.append({
            "id": item_id,
            "category": "specialty",
            "title_zh": badge["zh"],
            "title_en": badge["en"],
            "group_zh": badge.get("group_zh", "專科徽章"),
            "group_en": badge.get("group_en", "Proficiency"),
            "description_zh": badge.get("what_zh", ""),
            "description_en": badge.get("what_en", ""),
            "art": badge.get("art", ""),
            "emoji": "🎖️",
            "criteria_json": [],
            "order_index": index,
            # Keep the existing badge catalogue visible, but submission remains
            # disabled until the leader adds the real assessment requirements.
            "status": "published",
            "created_at": now,
            "updated_at": now,
        })
    if missing:
        # Supabase supports conflict-safe inserts, so two first-time page loads
        # cannot race on the stable catalogue IDs. Other drivers are single-
        # writer in normal use and append the missing rows in one batch.
        upsert = getattr(st.driver, "upsert_many", None)
        writer = getattr(st.driver, "append_many", None)
        if callable(upsert):
            upsert("assessment_items", missing)
        elif callable(writer):
            writer("assessment_items", missing)
        else:
            for row in missing:
                st.insert("assessment_items", row)
        rows.extend(missing)
    for row in refresh:
        # id-keyed update on every driver; only reached when the shipped copy
        # actually differs from what is stored.
        st.update("assessment_items", row.get("id"), row)
        rows = [row if str(r.get("id")) == row.get("id") else r for r in rows]
    return rows


def catalog(st, *, include_unpublished: bool = False, include_archived: bool = False) -> list[dict]:
    """All assessment items in stable order, seeding the existing badge pool."""
    rows = _seed_catalog(st)
    out = []
    for raw in rows:
        row = dict(raw)
        row["criteria"] = criteria_for(row)
        if not include_archived and row.get("status") == "archived":
            continue
        if not include_unpublished and row.get("status") != "published":
            continue
        out.append(row)
    return sorted(out, key=lambda row: (
        0 if row.get("category") == "specialty" else 1,
        int(float(row.get("order_index") or 0)),
        str(row.get("title_zh") or ""),
    ))


def parse_criteria_lines(zh_text: str, en_text: str) -> list[dict]:
    """Pair one criterion per line; English lines may be left blank."""
    zh_lines = [line.strip() for line in str(zh_text or "").splitlines() if line.strip()]
    en_lines = [line.strip() for line in str(en_text or "").splitlines() if line.strip()]
    if len(zh_lines) > MAX_CRITERIA:
        raise ValueError(f"最多只可加入 {MAX_CRITERIA} 項要求。")
    out = []
    for index, zh in enumerate(zh_lines, start=1):
        if len(zh) > MAX_CRITERION_LENGTH:
            raise ValueError("每項考核要求不可超過 240 字。")
        en = en_lines[index - 1] if index <= len(en_lines) else zh
        out.append({"id": f"c{index}", "zh": zh, "en": en[:MAX_CRITERION_LENGTH] or zh})
    return out


def item_from_form(form, *, existing: dict | None = None) -> dict:
    """Validate and normalize the leader's add/edit form."""
    existing = existing or {}
    category = str(form.get("category") or existing.get("category") or "other").strip()
    title_zh = str(form.get("title_zh") or "").strip()
    title_en = str(form.get("title_en") or "").strip()
    group_zh = str(form.get("group_zh") or "").strip()
    group_en = str(form.get("group_en") or "").strip()
    description_zh = str(form.get("description_zh") or "").strip()
    description_en = str(form.get("description_en") or "").strip()
    emoji = str(form.get("emoji") or existing.get("emoji") or "📋").strip()[:12]
    status = str(form.get("status") or existing.get("status") or "draft").strip()
    if category not in CATEGORIES:
        raise ValueError("請選擇專科徽章或其他考核項目。")
    if not title_zh:
        raise ValueError("請填寫中文名稱。")
    if len(title_zh) > 100 or len(title_en) > 100:
        raise ValueError("名稱不可超過 100 字。")
    if len(group_zh) > 80 or len(group_en) > 80:
        raise ValueError("組別不可超過 80 字。")
    if len(description_zh) > MAX_TEXT_LENGTH or len(description_en) > MAX_TEXT_LENGTH:
        raise ValueError("簡介不可超過 2,000 字。")
    if status not in ITEM_STATUSES:
        raise ValueError("無效的發佈狀態。")

    # Seed artwork is a local filename, not an arbitrary remote URL. Custom
    # items only use emoji; never allow a leader form to inject a URL or path.
    art = str(existing.get("art") or "") if category == "specialty" else ""
    criteria = parse_criteria_lines(form.get("criteria_zh", ""), form.get("criteria_en", ""))
    return {
        "category": category,
        "title_zh": title_zh,
        "title_en": title_en or title_zh,
        "group_zh": group_zh,
        "group_en": group_en or group_zh,
        "description_zh": description_zh,
        "description_en": description_en or description_zh,
        "art": art,
        "emoji": emoji or ("🎖️" if category == "specialty" else "📋"),
        "criteria_json": criteria,
        "order_index": _safe_order(form.get("order_index"), existing.get("order_index", 999)),
        "status": status,
        "updated_at": now_iso(),
    }


def _safe_order(value, default=999) -> int:
    try:
        return max(1, min(9999, int(float(value))))
    except (TypeError, ValueError):
        return max(1, min(9999, int(float(default or 999))))


def decorate_for_scout(st, user_id: str) -> list[dict]:
    """Published items plus each scout's latest attempt, newest first per item."""
    items = catalog(st)
    item_ids = {row["id"] for row in items}
    records = [row for row in st.list("assessment_records")
               if row.get("user_id") == user_id and row.get("item_id") in item_ids]
    latest = {}
    for row in sorted(records, key=lambda item: str(item.get("submitted_at") or "")):
        latest[row["item_id"]] = row
    for item in items:
        item["latest"] = latest.get(item["id"])
        item["can_submit"] = bool(item["criteria"]) and (
            not item["latest"] or item["latest"].get("status") == "rejected"
        )
    return items


def submission_criteria(record: dict) -> list[dict]:
    """The checklist as submitted, not a later-edited version of the item."""
    return criteria_for({"criteria_json": record.get("criteria_snapshot_json")})


def criteria_text(item: dict, language: str = "zh") -> str:
    """Multiline editor value, useful for forms and testable without templates."""
    key = "en" if language == "en" else "zh"
    return "\n".join(row.get(key) or row.get("zh") or "" for row in criteria_for(item))


def safe_slug(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return text[:48] or new_id()
