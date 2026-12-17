"""
The scout's own pages — 主頁 · 獎章 · 任務 · 獎品 · 紀錄 · 龍虎榜.

Forms post to real URLs, so the whole platform works with JavaScript off; when
the game layer *is* running it posts the same URLs with `X-Requested-With:
fetch` and gets JSON back (score, confetti events, updated rings) instead of a
redirect.
"""
from __future__ import annotations

import json

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer

from ..auth import needs_first_time, public_user, scout_required
from ..assessments import catalog as assessment_catalog, criteria_for as assessment_criteria_for
from ..assessments import decorate_for_scout as assessment_items_for_scout
from ..assessments import task_endpoint as assessment_task_endpoint
from ..content import (cave_adventure, cave_images, ceremony, ceremony_questions,
                       drill_images, drill_manual, drill_required_moves,
                       river_adventure, river_images)
from ..engine import (
    GAME_MAX_MS, GAME_MIN_MS, as_int, as_json, award_task_completion, build_suggestions,
    credit_opening_stages, evaluate_submission, game_areas, points_summary, progress_for,
    stage_list,
)
from ..content import member_badge_guide
from ..schema import TASK_TYPES, patrol_label
from ..util import now_iso
from .helpers import audit, fail, ok, store, wants_json
from .profile_routes import _card_display_url, _compact_card_picture

scout_routes = Blueprint("scout_routes", __name__)


# ── context builders ────────────────────────────────────────────────────────

def _active_announcements(st, audience: str = "scout") -> list[dict]:
    today = now_iso()[:10]
    rows = []
    for row in st.list("announcements"):
        if row.get("audience") not in ("all", audience):
            continue
        expires = str(row.get("expires_at") or "")[:10]
        if expires and expires < today:
            continue
        rows.append(row)
    rows.sort(key=lambda r: (not r.get("pinned"), str(r.get("created_at") or "")), reverse=False)
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    rows.sort(key=lambda r: bool(r.get("pinned")), reverse=True)
    return rows


def _home_context(user: dict) -> dict:
    st = store()
    progress = progress_for(st, user["id"])
    suggestions = build_suggestions(st, user, progress)
    return {
        # First-time scouts never reach Home before finishing setup.
        "url_ok": request.args.get("ok", ""),
        "progress": progress,
        "stats": progress["stats"],
        "overall": progress["overall"],
        "badges": progress["badges"],
        "suggestions": suggestions,
        "announcements": _active_announcements(st, "scout"),
        "next_task": progress["overall"]["next_task"],
        "daily": _daily_teaser(st, user["id"]),
        "gacha": _gacha_teaser(st, user),
        "feedback": _feedback_teaser(st, user["id"]),
        "assessments": _assessment_teaser(st, user["id"]),
    }


def _assessment_teaser(st, user_id: str):
    """Home 考核 section: the two assessment doors with their counts.

    None while no assessment is published — the section then stays off the
    page rather than showing two empty 0/0 tiles.
    """
    items = assessment_items_for_scout(st, user_id)
    specialty = [row for row in items if row.get("category") == "specialty"]
    other = [row for row in items if row.get("category") == "other"]
    if not specialty and not other:
        return None

    def done(rows):
        return sum(1 for row in rows
                   if (row.get("latest") or {}).get("status") == "completed")

    return {
        "specialty_total": len(specialty), "specialty_done": done(specialty),
        "other_total": len(other), "other_done": done(other),
    }



def _daily_teaser(st, user_id: str) -> dict:
    """The one-line card on Home: today's game, and whether it is still unpaid."""
    from .. import daily
    today = daily.today_key()
    meta = daily.GAMES[daily.puzzle()["kind"]]
    key = daily.ref_id(today)
    played = any(row.get("user_id") == user_id and row.get("entry_type") == "daily"
                 and row.get("ref_id") == key for row in st.list("points_ledger"))
    return {"date": today, "kind": daily.puzzle()["kind"], "meta": meta,
            "played": played, "points": daily.POINTS_FAST}


def _feedback_teaser(st, user_id: str) -> dict:
    """Home tile for the 意見箱: how many of this scout's entries still wait."""
    from .feedback_routes import teaser
    return teaser(st, user_id)


def _gacha_teaser(st, user: dict):
    """Home strip for unopened packs. Hidden when a leader switches 抽卡 off."""
    from ..gacha import enabled, summary
    if not enabled(st.settings_cached()):
        return None
    return summary(st, user)


# ── 主頁 ────────────────────────────────────────────────────────────────────

@scout_routes.get("/home")
@scout_required
def home():
    return render_template("scout/home.html", **_home_context(g.user))


# ── 獎章 / journey map ──────────────────────────────────────────────────────

def _quest_started(st, user_id: str, badge_id: str) -> bool:
    """Casting off is a journey move, NOT an automatic syllabus task award."""
    return any(row.get("actor_id") == user_id and row.get("action") == "start_quest"
               and row.get("entity_id") == badge_id for row in st.list("audit_log"))


def _game_kind_for(task: dict, badge: dict | None) -> str:
    """Which arcade game this task is: 'cave', 'bridge', 'drill', 'flag' or ''.

    A game plays in its own full-bleed page (`/tasks/<id>/cave`,
    `/tasks/<id>/bridge`, `/tasks/<id>/drill`) rather than the ordinary task
    form, and finishing it files the item. The kind is read from the area the
    task fills, so the leader keeps one place —
    the badge guide — to say which game lives where.
    """
    if not badge or task.get("type") != "quiz":
        return ""
    kind = ((as_json(task.get("config_json"), {}) or {}).get("kind") or "").strip()
    for area in (game_areas(badge) or []):
        game = area.get("game") or {}
        if game.get("task_code") != task.get("code") or not game.get("ready"):
            continue
        area_kind = (game.get("kind") or "").strip()
        if area_kind in ("cave", "bridge", "drill", "flag", "patrol") and (not kind or kind == area_kind):
            return area_kind
    return ""


def _is_badge_cave_task(task: dict, badge: dict | None) -> bool:
    """The assigned cave is the only way to complete item 4's game slot."""
    if not cave_adventure().get("groups"):
        return False
    return _game_kind_for(task, badge) == "cave"


def _is_badge_bridge_task(task: dict, badge: dict | None) -> bool:
    """The assigned crossing is the only way to complete item 5's game slot."""
    if not river_adventure().get("stages"):
        return False
    return _game_kind_for(task, badge) == "bridge"


def _is_badge_drill_task(task: dict, badge: dict | None) -> bool:
    """The assigned drill ground is the only way to complete item 6's game slot."""
    if not drill_manual().get("sections"):
        return False
    return _game_kind_for(task, badge) == "drill"


def _is_badge_flag_task(task: dict, badge: dict | None) -> bool:
    """The valley flagpole is the only way to complete items 7 to 10."""
    if not ceremony().get("stations"):
        return False
    return _game_kind_for(task, badge) == "flag"


def _is_badge_patrol_task(task: dict, badge: dict | None) -> bool:
    """The patrol cards on the bluff are the only way to complete item 2.

    Unlike the other games there is no content file to check: the cards are
    the patrol itself, read live from accounts and profiles.
    """
    return _game_kind_for(task, badge) == "patrol"


@scout_routes.get("/badges")
@scout_required
def badges():
    """The progressive-award ladder. The top-level 考核 menu is a category hub."""
    st = store()
    progress = progress_for(st, g.user["id"])
    done = st.get("tasks", request.args.get("done", "")) if request.args.get("done") else None
    return render_template("scout/badges.html", progress=progress, badges=progress["badges"],
                           overall=progress["overall"], stats=progress["stats"],
                           done_task=done, url_err=request.args.get("err", ""))


@scout_routes.get("/assessments")
@scout_required
def assessment_hub():
    """Three clear doors: progressive awards, specialty badges, other checks."""
    st = store()
    progress = progress_for(st, g.user["id"])
    all_items = assessment_items_for_scout(st, g.user["id"])
    specialty = [row for row in all_items if row.get("category") == "specialty"]
    other = [row for row in all_items if row.get("category") == "other"]
    return render_template(
        "scout/assessment_hub.html", progress=progress,
        badges=progress["badges"], overall=progress["overall"], stats=progress["stats"],
        specialty_items=specialty, other_assessments=other,
        specialty_done=sum(1 for row in specialty
                          if (row.get("latest") or {}).get("status") == "completed"),
        other_done=sum(1 for row in other
                       if (row.get("latest") or {}).get("status") == "completed"),
    )


def _assessment_list(category: str, title_zh: str, title_en: str,
                     description_zh: str, description_en: str,
                     emoji: str, empty_zh: str, empty_en: str):
    st = store()
    progress = progress_for(st, g.user["id"])
    items = [row for row in assessment_items_for_scout(st, g.user["id"])
             if row.get("category") == category]
    return render_template(
        "scout/assessment_list.html", items=items,
        task_urls={row["id"]: url_for(assessment_task_endpoint(row["id"]))
                   for row in items if assessment_task_endpoint(row["id"])},
        stats=progress["stats"], page_title_zh=title_zh, page_title_en=title_en,
        page_description_zh=description_zh, page_description_en=description_en,
        page_emoji=emoji, empty_zh=empty_zh, empty_en=empty_en,
        done_count=sum(1 for row in items
                       if (row.get("latest") or {}).get("status") == "completed"),
    )


@scout_routes.get("/assessments/specialty")
@scout_required
def specialty_badges():
    return _assessment_list(
        "specialty", "專科徽章", "Proficiency badges",
        "查看專科徽章要求；完成後逐項勾選並提交給領袖批核。",
        "Review each proficiency-badge checklist, then submit it to a leader.",
        "🏅", "暫時沒有已發佈的專科徽章。", "No proficiency badges have been published yet.",
    )


@scout_routes.get("/assessments/other")
@scout_required
def other_assessments():
    return _assessment_list(
        "other", "其他考核", "Other assessments",
        "查看團內新增的考核項目和要求清單。",
        "Review other assessment items and their requirements.",
        "📋", "暫時沒有其他考核項目。", "No other assessment items yet.",
    )


CHILD_PROTECTION_ITEM = "child-protection-comic"
COMIC_MAX_BYTES = 4_000_000
COMIC_EXTS = {"png", "jpg", "jpeg", "webp", "pdf"}


def _latest_assessment_record(st, item_id: str):
    mine = sorted(
        [row for row in st.list("assessment_records")
         if row.get("user_id") == g.user["id"] and row.get("item_id") == item_id],
        key=lambda row: str(row.get("submitted_at") or ""), reverse=True,
    )
    return mine[0] if mine else None


@scout_routes.get("/assessments/child-protection")
@scout_required
def child_protection_task():
    """保護兒童章 task page — the door behind the 其他考核 entry: read the
   33-slide deck, write the eight sentences, make the comic with Gemini,
    then upload the artwork for a leader to approve."""
    st = store()
    item = next((row for row in assessment_catalog(st)
                 if row.get("id") == CHILD_PROTECTION_ITEM), None)
    if not item:
        abort(404)
    progress = progress_for(st, g.user["id"])
    return render_template(
        "scout/child_protection.html", item=item,
        latest=_latest_assessment_record(st, CHILD_PROTECTION_ITEM),
        stats=progress["stats"], overall=progress["overall"],
    )


@scout_routes.post("/assessments/child-protection/submit")
@scout_required
def child_protection_submit():
    """File the comic for leader approval — the same record the review queue
    already reads, plus the artwork itself on the unit's storage."""
    st = store()
    item = next((row for row in assessment_catalog(st)
                 if row.get("id") == CHILD_PROTECTION_ITEM), None)
    if not item:
        abort(404)
    criteria = item.get("criteria") or assessment_criteria_for(item)
    latest = _latest_assessment_record(st, CHILD_PROTECTION_ITEM)
    if latest and latest.get("status") in ("pending", "completed"):
        message = ("已經提交，等候領袖批核。" if latest.get("status") == "pending"
                   else "這項考核已獲批核。")
        return fail(409, "assessment_already_filed", message,
                    "This assessment is already waiting for review or approved.")
    selected = {str(value) for value in request.form.getlist("criteria_done")}
    required = {str(row["id"]) for row in criteria}
    if selected != required:
        return fail(400, "assessment_incomplete", "請先勾選所有已完成的考核要求。",
                    "Tick every requirement before submitting.")
    notes = str(request.form.get("notes") or "").strip()
    if len(notes) > 2000:
        return fail(400, "assessment_notes_long", "備註不可超過 2,000 字。",
                    "Notes must be 2,000 characters or fewer.")
    file = request.files.get("comic")
    original = str(getattr(file, "filename", "") or "")
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if file is None or ext not in COMIC_EXTS:
        return fail(400, "comic_file", "請選擇漫畫成品（圖片或 PDF）。",
                    "Please choose the comic file (an image or PDF).")
    data = file.read()
    if not data:
        return fail(400, "comic_file", "請選擇漫畫成品（圖片或 PDF）。",
                    "Please choose the comic file (an image or PDF).")
    if len(data) > COMIC_MAX_BYTES:
        return fail(400, "comic_too_big",
                    "作品檔案不可超過 4MB，請壓縮圖片或改用截圖後再試。",
                    "The file must be 4MB or smaller — compress it or screenshot it and try again.")
    if ext == "pdf":
        mime = "application/pdf"
    else:
        # pictures travel as AVIF/WebP like every other image on the platform
        data, mime, ext = _compact_card_picture(data, file.mimetype or "image/png", ext)
    uploaded = st.upload_file(name=f"comic-{g.user['id']}.{ext}", mime_type=mime, data=data)
    url = _card_display_url(uploaded)
    record = st.insert("assessment_records", {
        "user_id": g.user["id"], "item_id": CHILD_PROTECTION_ITEM,
        "criteria_snapshot_json": criteria,
        "checklist_json": sorted(required),
        "notes": notes, "status": "pending", "leader_comment": "",
        "submitted_at": now_iso(), "decided_at": "", "decided_by": "",
        "attachment_url": url, "attachment_id": str(uploaded.get("id") or ""),
        "attachment_name": original[:200],
    })
    audit(g.user, "assessment_submit", "assessment_records", record["id"],
          {"item_id": CHILD_PROTECTION_ITEM, "category": item.get("category"),
           "attachment": True})
    # Older rejected attempts keep their own files: the review history stays
    # viewable, and the newest submission is the one a leader judges.
    if wants_json():
        return ok(id=record["id"], status="pending", attachment_url=url)
    flash({"kind": "success", "zh": "已上載漫畫，等候領袖批核。",
           "en": "Comic uploaded — waiting for a leader to review."}, "result")
    return redirect(url_for("scout_routes.child_protection_task"))


@scout_routes.post("/badges/assessments/<item_id>/submit")
@scout_required
def assessment_submit(item_id: str):
    """File a completed requirements checklist for leader approval."""
    st = store()
    item = next((row for row in assessment_catalog(st)
                 if row.get("id") == item_id), None)
    if not item:
        abort(404)
    task_url = assessment_task_endpoint(item.get("id"))
    if task_url:
        # This item submits from its own task page (artwork and all): the
        # bare checklist door would let a scout skip the comic entirely.
        if wants_json():
            return fail(409, "assessment_task_page", "請到任務頁提交作品。",
                        "Submit this one from its task page instead.")
        return redirect(url_for(task_url))
    criteria = item.get("criteria") or assessment_criteria_for(item)
    if not criteria:
        return fail(400, "assessment_not_ready", "這項考核的要求尚未設定。",
                    "The assessment requirements are not set yet.")

    mine = sorted(
        [row for row in st.list("assessment_records")
         if row.get("user_id") == g.user["id"] and row.get("item_id") == item_id],
        key=lambda row: str(row.get("submitted_at") or ""), reverse=True,
    )
    latest = mine[0] if mine else None
    if latest and latest.get("status") in ("pending", "completed"):
        message = ("已經提交，等候領袖批核。" if latest.get("status") == "pending"
                   else "這項考核已獲批核。")
        return fail(409, "assessment_already_filed", message,
                    "This assessment is already waiting for review or approved.")

    body = request.get_json(silent=True) or {}
    selected = body.get("criteria_done") if body else request.form.getlist("criteria_done")
    if not isinstance(selected, list):
        selected = [selected] if selected not in (None, "") else []
    selected = {str(value) for value in selected}
    required = {str(row["id"]) for row in criteria}
    if selected != required:
        return fail(400, "assessment_incomplete", "請先勾選所有已完成的考核要求。",
                    "Tick every requirement before submitting.")
    notes = str((body.get("notes") if body else request.form.get("notes", "")) or "").strip()
    if len(notes) > 2000:
        return fail(400, "assessment_notes_long", "備註不可超過 2,000 字。",
                    "Notes must be 2,000 characters or fewer.")

    record = st.insert("assessment_records", {
        "user_id": g.user["id"], "item_id": item_id,
        "criteria_snapshot_json": criteria,
        "checklist_json": sorted(required),
        "notes": notes, "status": "pending", "leader_comment": "",
        "submitted_at": now_iso(), "decided_at": "", "decided_by": "",
    })
    audit(g.user, "assessment_submit", "assessment_records", record["id"],
          {"item_id": item_id, "category": item.get("category")})
    if wants_json():
        return ok(id=record["id"], status="pending")
    flash({"kind": "success", "zh": "已提交考核清單，等候領袖批核。",
           "en": "Checklist submitted — waiting for a leader to review."}, "result")
    endpoint = ("scout_routes.specialty_badges" if item.get("category") == "specialty"
                else "scout_routes.other_assessments")
    return redirect(url_for(endpoint))


@scout_routes.get("/badges/<badge_id>")
@scout_required
def badge_detail(badge_id: str):
    """會員章 是 one page: 玩法 — the story, the treasure map, the areas.

    Every door to the badge (the 主頁 tile, the 獎章 journey map, any old link)
    lands here; `?intro=1` is kept as an alias. `?started=1` — where 划出去 sends
    the scout — is the same page with the 冒險開始！ strip on top. A badge whose
    guide carries no quest keeps the plain requirement list.
    """
    st = store()
    progress = progress_for(st, g.user["id"])
    badge = next((b for b in progress["badges"] if b["id"] == badge_id), None)
    if not badge:
        abort(404)
    context = dict(badge=badge, progress=progress, stats=progress["stats"],
                   overall=progress["overall"])
    guide = badge.get("guide") or {}
    if not guide.get("quest"):
        return render_template("scout/badge_detail.html", **context)
    context["guide"] = guide
    context["stages"] = stage_list(st, user=g.user, badge=badge)
    # The quest the page reads is the leader's stored guide, with the shipped
    # content file filling any newer key (the intro slides, 2026-10-18) the
    # stored copy does not carry yet — a leader's own wording always wins.
    context["quest"] = {**((member_badge_guide().get("quest") or {})),
                        **(guide.get("quest") or {})}
    # The voyage starts without awarding a hidden task: the audit entry marks
    # the cast-off, and the game progress places the scout on the treasure map.
    context["started"] = (_quest_started(st, g.user["id"], badge_id)
                          or any(stage["game_done"] for stage in context["stages"])
                          or request.args.get("started") == "1")
    # A first-time scout is told the story as a click-through picture intro;
    # once the quest has begun (or the story is replayed) the page opens
    # straight on the escape route. `?intro=1` replays the pictures.
    context["intro"] = ((not context["started"])
                        or request.args.get("intro") == "1")
    context["intro_slides"] = context["quest"].get("intro_slides") or []
    return render_template("scout/badge_intro.html", **context)


@scout_routes.get("/badges/<badge_id>/requirements")
@scout_required
def badge_requirements(badge_id: str):
    """The 11 items in full: requirements, who checks them, and the resources."""
    st = store()
    progress = progress_for(st, g.user["id"])
    badge = next((b for b in progress["badges"] if b["id"] == badge_id), None)
    if not badge:
        abort(404)
    return render_template("scout/badge_detail.html", badge=badge, progress=progress,
                           stats=progress["stats"], overall=progress["overall"])


@scout_routes.post("/badges/<badge_id>/start")
@scout_required
def start_quest(badge_id: str):
    """開始冒險 — the opening stage is credited and the star lights up."""
    st = store()
    progress = progress_for(st, g.user["id"])
    badge = next((b for b in progress["badges"] if b["id"] == badge_id), None)
    if not badge:
        abort(404)
    if badge.get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")
    if badge.get("is_game_badge"):
        # There is no other task in area one. Casting off must not complete M01
        # or award points; the first real progress is clearing the cave.
        first = not _quest_started(st, g.user["id"], badge_id)
        if first:
            audit(g.user, "start_quest", "badges", badge_id)
        credited = []
    else:
        credited = credit_opening_stages(st, user=g.user, badge=badge)
        first = bool(credited)
    trail = url_for("scout_routes.badge_detail", badge_id=badge_id,
                    started=1 if first else None)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, trail=trail, credited=[t["code"] for t in credited],
                       message_zh="冒險開始！", message_en="The adventure begins!")
    return redirect(trail)


# ── the task player ─────────────────────────────────────────────────────────

def as_int_or(value, default=None):
    """A tolerant int for comparing a stored answer with the key."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _elapsed_ms(raw) -> int:
    """遊戲 2、3 交回來的完成時間（毫秒）—— 只收合理的鐘。

    少於 8 秒（誤按）或長過 6 小時（開了頁走開）一律記 0，即「沒有計時」；
    榜上仍然見到這個童軍玩完了，只是不排名次。
    """
    value = as_int_or(raw, 0)
    return value if GAME_MIN_MS <= value <= GAME_MAX_MS else 0


def _cave_option_text(option) -> tuple[str, str]:
    """Existing bank options are strings; leader-edited ones can be bilingual."""
    if isinstance(option, dict):
        zh = str(option.get("zh") or option.get("en") or "")
        en = str(option.get("en") or option.get("zh") or "")
        return zh, en
    return str(option), str(option)


def _cave_run_signer() -> URLSafeTimedSerializer:
    """Pin an opened cave to its answer key so mid-run leader edits stay fair."""
    return URLSafeTimedSerializer(current_app.secret_key, salt="cave-question-bank-v1")


def _cave_run_key(task_id: str, questions: list[dict]) -> str:
    # Only the grading essentials go into the signed token, not the whole bank.
    # Each browser tab gets its own copy; nothing about a scout's run is stored
    # until all 50 questions have been answered and the exit is reached.
    return _cave_run_signer().dumps({
        "task": task_id, "scout": g.user["id"],
        "questions": [[q.get("id"), as_int_or(q.get("answer"), -1),
                       len(q.get("options") or [])] for q in questions],
    })


def _game_url(task: dict, kind: str) -> str:
    """The one URL that opens a game — the same routing the map's button uses."""
    if kind == "cave":
        return url_for("scout_routes.task_cave", task_id=task["id"])
    if kind == "bridge":
        return url_for("scout_routes.task_bridge", task_id=task["id"])
    if kind == "drill":
        return url_for("scout_routes.task_drill", task_id=task["id"])
    if kind == "flag":
        return url_for("scout_routes.task_flag", task_id=task["id"])
    if kind == "patrol":
        return url_for("scout_routes.task_patrol", task_id=task["id"])
    return url_for("scout_routes.task_player", task_id=task["id"])


def _journey_next(user: dict, task: dict) -> dict | None:
    """The next game still to be played after this one, if it is ready.

    This is the map's own rule — walk the five areas in order and offer the first
    one whose game is built and not yet cleared — so the button at the cave mouth
    says exactly what the treasure map says next. A crossing that is laid or a
    manual that is studied but still waiting on the leader's approval counts as
    played: the walk moves on, and the code can be typed in any time afterwards.
    """
    st = store()
    badge = st.get("badges", task.get("badge_id"))
    if not badge:
        return None
    guide = as_json(badge.get("guide_json"), {}) or {}
    areas = (guide.get("quest") or {}).get("areas") or []
    if not areas:
        return None
    done = {row.get("task_id") for row in st.list("progress_records")
            if row.get("user_id") == user["id"]
            and row.get("status") in ("completed", "crossed", "studied")}
    tasks = [t for t in st.list("tasks") if t.get("badge_id") == badge["id"]]
    for area in areas:
        game = area.get("game") or {}
        code = str(game.get("task_code") or "")
        found = next((t for t in tasks if t.get("code") == code), None)
        if not game.get("ready") or not found or found.get("status") != "published":
            continue
        if found["id"] == task["id"] or found["id"] in done:
            continue
        return {"n": area.get("n") or game.get("n") or 0, "task": found,
                "kind": str(game.get("kind") or ""),
                "name_zh": game.get("name_zh") or found.get("title_zh") or "",
                "name_en": game.get("name_en") or found.get("title_en") or ""}
    return None


def _task_context(user: dict, task_id: str) -> dict | None:
    st = store()
    task = st.get("tasks", task_id)
    if not task:
        return None
    progress = progress_for(st, user["id"])
    badge = next((b for b in progress["badges"] if b["id"] == task.get("badge_id")), None)
    decorated = next((t for t in (badge or {}).get("tasks", []) if t["id"] == task_id), None)
    if not decorated:
        return None
    index = next((i for i, t in enumerate(badge["tasks"]) if t["id"] == task_id), 0)
    # The answer key is added back only once the scout has submitted the paper —
    # never before, or the quiz would be pointless. This is a self-check paper
    # (自行考核) with unlimited retakes, so the review is handed over either way:
    # it is how the scout learns the bits they missed.
    from ..engine import as_json

    questions = as_json(task.get("config_json"), {}).get("questions") or []
    answer_key: list = []
    quiz_review: list = []
    if task.get("type") == "quiz" and decorated.get("answers_json"):
        given = as_json(decorated.get("answers_json"), [])
        answer_key = [q.get("answer") for q in questions]
        for index, question in enumerate(questions):
            # form answers arrive as strings; the review works in indices
            mine = as_int_or(given[index]) if index < len(given) else None
            key = as_int_or(question.get("answer"))
            ok = mine is not None and mine == key
            quiz_review.append({
                "n": index + 1,
                "q_zh": question.get("q_zh", ""), "q_en": question.get("q_en", ""),
                "options": question.get("options") or [],
                "given": mine, "answer": key, "correct": ok,
                "explain_zh": question.get("explain_zh", ""),
                "explain_en": question.get("explain_en", ""),
                "review_note": question.get("review_note", ""),
            })
    return {
        "task": decorated,
        "answer_key": answer_key,
        "quiz_review": quiz_review,
        # A game owns its item: /tasks/<id> redirects to the game, never a form.
        "cave_ready": _is_badge_cave_task(task, badge),
        "bridge_ready": _is_badge_bridge_task(task, badge),
        "drill_ready": _is_badge_drill_task(task, badge),
        "flag_ready": _is_badge_flag_task(task, badge),
        "patrol_ready": _is_badge_patrol_task(task, badge),
        "badge": badge,
        "progress": progress,
        "stats": progress["stats"],
        "position": index + 1,
        "type_meta": TASK_TYPES.get(task.get("type"), {}),
        "next_task": badge["tasks"][index + 1] if index + 1 < len(badge["tasks"]) else None,
    }


@scout_routes.get("/tasks/<task_id>")
@scout_required
def task_player(task_id: str):
    context = _task_context(g.user, task_id)
    if not context:
        abort(404)
    if context["cave_ready"]:
        # Old links to item 4 reach the game, never another 50-question form.
        return redirect(url_for("scout_routes.task_cave", task_id=task_id))
    if context["bridge_ready"]:
        return redirect(url_for("scout_routes.task_bridge", task_id=task_id))
    if context["drill_ready"]:
        return redirect(url_for("scout_routes.task_drill", task_id=task_id))
    if context["flag_ready"]:
        return redirect(url_for("scout_routes.task_flag", task_id=task_id))
    if context["patrol_ready"]:
        return redirect(url_for("scout_routes.task_patrol", task_id=task_id))
    return render_template("scout/task.html", **context)


@scout_routes.get("/tasks/<task_id>/cave")
@scout_required
def task_cave(task_id: str):
    """第 4 項的洞穴歷險 — the badge's first game: four walls, then 50 questions.

    The game is *client-side* (so it also plays inside the offline demo file):
    this route hands it the wall paintings with their timelines, and the fifty
    questions of the bank sorted into the four groups the walls teach, with the
    options in a shuffled order and the words for every button. The answers are
    automatically filed on reaching the exit through `POST /tasks/<id>/cave-submit`
    — the only submission path for this item. There is no separate paper to sit.
    """
    from ..engine import as_json

    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["cave_ready"] or task.get("status") != "published":
        abort(404)
    if context["badge"].get("locked"):
        abort(403)
    adventure = cave_adventure()

    config = as_json(task.get("config_json"), {})
    # the leader may have rewritten a wall's teaching text; lay it over the story
    wall_text = config.get("walls") if isinstance(config.get("walls"), dict) else {}
    bank = [q for q in (config.get("questions") or []) if isinstance(q, dict)]
    by_id = {q.get("id"): (index, q) for index, q in enumerate(bank)}
    groups = []
    for group in adventure["groups"]:
        override = wall_text.get(str(group.get("n")))
        if isinstance(override, dict) and override:
            group = {**group, "wall": {**(group.get("wall") or {}), **override}}
        questions = []
        for qid in group.get("questions") or []:
            found = by_id.get(qid)
            if not found:
                continue                                   # a question the bank no longer has
            bank_index, question = found
            options = list(question.get("options") or [])
            answer = as_int_or(question.get("answer"))
            if answer is None or not (0 <= answer < len(options)):
                continue
            # the right answer sits in a different place question by question, so
            # pressing the same spot teaches nothing
            order = list(range(len(options)))
            order.insert(len(questions) % len(options), order.pop(answer))
            ordered_options = []
            for position, i in enumerate(order):
                zh, en = _cave_option_text(options[i])
                ordered_options.append({
                    "label": zh, "label_zh": zh, "label_en": en,
                    "idx": i, "ok": i == answer,
                    "key": f"{group['n']}-{len(questions)}-{position}",
                })
            questions.append({
                "id": qid, "bank": bank_index,
                "q_zh": question.get("q_zh") or "", "q_en": question.get("q_en") or "",
                "explain_zh": question.get("explain_zh") or "",
                "explain_en": question.get("explain_en") or "",
                "options": ordered_options,
            })
        if questions:
            groups.append({**group, "questions": questions})
    if not groups:
        abort(404)  # do not redirect to the form: this item has no paper

    onward = _journey_next(g.user, task)
    scenes = {**adventure, "groups": groups,
              "labels": adventure.get("labels") or {},
              "score": {"per_question": config.get("per_question", 2),
                        "max": 100, "completion": "all_questions"},
              "run_key": _cave_run_key(task_id, bank),
              "submit_url": url_for("scout_routes.cave_submit", task_id=task_id),
              "badge_url": url_for("scout_routes.badge_detail", badge_id=task["badge_id"])}
    return render_template(
        "scout/cave.html",
        task=context["task"], badge=context["badge"],
        adventure=scenes, scene_json=json.dumps(scenes, ensure_ascii=False),
        art_names=cave_images(adventure),
        badge_url=scenes["badge_url"],
        next_game=({"url": _game_url(onward["task"], onward["kind"]), **onward}
                   if onward else None),
    )


@scout_routes.post("/tasks/<task_id>/cave-submit")
@scout_required
def cave_submit(task_id: str):
    """Completing all 50 cave questions clears game 1, regardless of score.

    The server still grades each first attempt for feedback, but it only files
    a win when all 50 valid answers arrive. An incomplete POST cannot skip the
    walls, and the ordinary quiz pass mark still applies to OTHER tasks.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["cave_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")
    config = as_json(task.get("config_json"), {})
    questions = [q for q in (config.get("questions") or []) if isinstance(q, dict)]
    if len(questions) != 50:
        return fail(503, "cave_unavailable", "山洞遊戲正在準備中", "The cave is not ready yet")
    # An opened cave carries a signed snapshot of its 50 answer indices and
    # option counts. If a leader edits a question while a scout is playing,
    # grade the answers as they were shown at entry, not against the new bank.
    # Old clients with no key can still finish against the current bank.
    run_key = request.form.get("run_key")
    if run_key is not None:
        try:
            run = _cave_run_signer().loads(run_key, max_age=7 * 86400)
        except BadSignature:
            return fail(400, "cave_run_expired", "這一局的記錄已失效，請重新進入山洞。",
                        "This cave run expired. Please reopen the cave.")
        keys = run.get("questions") if isinstance(run, dict) else None
        if (not isinstance(keys, list) or len(keys) != 50
                or run.get("task") != task_id or run.get("scout") != g.user["id"]
                or any(not isinstance(row, list) or len(row) != 3
                       or row[0] != q.get("id") or type(row[1]) is not int
                       or type(row[2]) is not int or not (3 <= row[2] <= 4)
                       or not (0 <= row[1] < row[2])
                       for row, q in zip(keys, questions))):
            return fail(400, "cave_run_mismatch", "這一局與帳戶或題庫不符，請重新進入山洞。",
                        "This cave run does not match your account or its question bank.")
        expected = [row[1] for row in keys]
        sizes = [row[2] for row in keys]
    else:
        expected = [as_int_or(q.get("answer"), -1) for q in questions]
        sizes = [len(q.get("options") or []) for q in questions]

    # The cave shuffles options visually; each first attempt arrives as its
    # original bank index. Require all 50 *valid* indices before giving credit.
    # Merely POSTing an empty form or supplying impossible choices is not a run.
    answers = [request.form.get(f"q{i}") for i in range(50)]
    if any(answer is None or len(answer) > 3 or not answer.isdecimal() or
           not (0 <= int(answer) < size)
           for answer, size in zip(answers, sizes)):
        return fail(400, "cave_incomplete", "請先完成山洞的全部 50 題。",
                    "Finish all 50 cave questions before completing the game.")

    correct = sum(int(given) == answer for given, answer in zip(answers, expected))
    # The cave reports every graded tap: how many in all, and how many were
    # wrong (a wrong turn, a retry after a dead end, or a stretch that had to
    # start again). Those extra taps lower the *accuracy* — a scout who guessed
    # their way through the first stretch ends with a visibly lower figure —
    # but never the mark: the mark stays the first-try percentage, which is
    # what the progress record has always held.
    wrong_taps = min(max(as_int_or(request.form.get("wrong"), 0), 0), 500)
    tries = min(max(as_int_or(request.form.get("tries"), 0), len(expected) + wrong_taps), 1000)
    right_taps = max(tries - wrong_taps, len(expected))
    tries = right_taps + wrong_taps
    graded = {"correct": correct, "total": len(expected),
              "score": round(correct / len(expected) * 100),
              "tries": tries,
              "accuracy": round(right_taps / tries * 100) if tries else 100}
    detail = {"correct": graded["correct"], "total": graded["total"], "score": graded["score"],
              "tries": graded["tries"], "wrong": wrong_taps, "accuracy": graded["accuracy"]}
    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    already_done = any(r.get("status") == "completed" for r in mine)
    if not already_done:
        progress = progress_for(st, g.user["id"])
        badge = next((b for b in progress["badges"] if b["id"] == task.get("badge_id")), None)
        decorated = next((t for t in (badge or {}).get("tasks", []) if t["id"] == task_id), None)
        record = st.insert("progress_records", {
            "user_id": g.user["id"], "badge_id": task.get("badge_id"), "task_id": task_id,
            "attempt_no": len(mine) + 1, "status": "completed",
            "score": graded["score"], "leader_comment": "",
            "answers_json": json.dumps(answers, ensure_ascii=False),
            "checklist_json": None, "evidence_url": "", "reflection_text": "",
            "points_awarded": 0, "submitted_at": now_iso(),
            "decided_at": now_iso(), "decided_by": "auto",
        })
        if decorated:
            award_task_completion(st, user=g.user, task=decorated, badge=badge,
                                  record=record, awarded_by="auto")
        audit(g.user, "cave_submit", "tasks", task_id,
              {"status": "completed", "score": graded["score"]})
    return ok(score=graded["score"], passed=True, status="completed",
              already_done=already_done, detail=detail,
              message_zh="已走完山洞，遊戲 1 通關！成績只供回顧。",
              message_en="Cave complete! Game 1 cleared; your score is for review only.")


@scout_routes.get("/tasks/<task_id>/bridge")
@scout_required
def task_bridge(task_id: str):
    """第 5 項的迷霧渡口 — the badge's second game: three stages, planks in order.

    Like the cave, the whole thing runs in the browser (so it also plays inside
    the offline demo file) from the content in `content/member-badge/river.json`.
    The route hands over the three teaching cards, their planks and every line of
    text. Finishing all three stages crosses the river, but the crossing is only
    the first half of game 2: the scout then sees the leader for the 考核
    (recite the motto, Promise and Law, and say how the Law is lived); the leader
    approves it in the leader account. `POST /tasks/<id>/bridge-submit` files the
    crossing, and `GET /tasks/<id>/status` tells the assess card when the leader
    has approved.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["bridge_ready"] or task.get("status") != "published":
        abort(404)
    if context["badge"].get("locked"):
        abort(403)
    adventure = river_adventure()
    stages = []
    for stage in adventure["stages"]:
        planks = [p for p in (stage.get("planks") or []) if p.get("key")]
        if not planks:
            continue
        stages.append({**stage, "planks": planks})
    if not stages:
        abort(404)

    # where this scout stands: a crossing already laid (waiting on the code), or
    # the item already finished. The game opens straight onto the assess card in
    # the first case, so the code can be typed without laying the planks again.
    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    completed_now = any(r.get("status") == "completed" for r in mine)
    crossed_now = not completed_now and any(r.get("status") == "crossed" for r in mine)
    onward = _journey_next(g.user, task)

    scenes = {
        **adventure,
        "stages": stages,
        "labels": adventure.get("labels") or {},
        "assess": adventure.get("assess") or {},
        "submit_url": url_for("scout_routes.bridge_submit", task_id=task_id),
        "status_url": url_for("scout_routes.task_status", task_id=task_id),
        "badge_url": url_for("scout_routes.badge_detail", badge_id=task["badge_id"]),
        "plank_total": sum(len(stage["planks"]) for stage in stages),
        "crossed_now": crossed_now,
        "completed_now": completed_now,
        "next_game": ({"name_zh": onward["name_zh"], "name_en": onward["name_en"],
                       "url": _game_url(onward["task"], onward["kind"])}
                      if onward else None),
    }
    config = context["task"].get("config_json") or {}
    config = json.loads(config) if isinstance(config, str) else config
    return render_template(
        "scout/bridge.html",
        task=context["task"], badge=context["badge"],
        adventure=scenes, scene_json=json.dumps(scenes, ensure_ascii=False),
        art_names=river_images(adventure),
        badge_url=scenes["badge_url"],
        crossed_now=crossed_now,
        # the item's own revision links (promise, Law, the leader's sheet)
        links=[row for row in (config.get("links") or []) if row.get("url")],
    )


@scout_routes.post("/tasks/<task_id>/bridge-submit")
@scout_required
def bridge_submit(task_id: str):
    """Laying every stage crosses the river — but a crossing is not the item yet.

    The record goes in as `crossed`: the words are proven in order, and the scout
    is sent to the leader for the 考核 (recite, and explain how the Law is lived).
    Item 5 is cleared when the leader approves the crossing in the leader account.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["bridge_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")
    adventure = river_adventure()
    stages = [{**stage, "planks": [p for p in (stage.get("planks") or []) if p.get("key")]}
              for stage in (adventure.get("stages") or [])]
    stages = [stage for stage in stages if stage["planks"]]
    if len(stages) < 3:
        return fail(503, "bridge_unavailable", "渡口遊戲正在準備中", "The crossing is not ready yet")

    # The client reports each stage's laid order as plank keys. A stage may carry
    # planks that read the same, so the board is judged by what each plank says,
    # not by which copy was lifted: any copy of the right word is the right word.
    # (The Law's boards now carry their first word — 童軍信用, 童軍待人 … — so a
    # line no longer repeats 童軍, but the tolerant rule is kept for edits.) Every stage must
    # still arrive complete, with no key lifted twice: a half-filled bridge
    # cannot be handed in as a crossing.
    for stage in stages:
        wanted = [(p.get("zh") or p.get("en") or "") for p in stage["planks"]]
        by_key = {p["key"]: (p.get("zh") or p.get("en") or "") for p in stage["planks"]}
        given = request.form.getlist(f"stage{stage['n']}")
        laid = [by_key[key] for key in given if key in by_key]
        if (len(given) != len(wanted) or len(set(given)) != len(given)
                or len(laid) != len(given) or laid != wanted):
            return fail(400, "bridge_incomplete",
                        f"第 {stage['n']} 關的木板還未排好，請先鋪好三關。",
                        f"Stage {stage['n']} of the crossing is not finished yet.")

    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    already_done = any(r.get("status") == "completed" for r in mine)
    already_crossed = any(r.get("status") == "crossed" for r in mine)
    if not already_done and not already_crossed:
        st.insert("progress_records", {
            "user_id": g.user["id"], "badge_id": task.get("badge_id"), "task_id": task_id,
            "attempt_no": len(mine) + 1, "status": "crossed", "score": None,
            "leader_comment": "",
            "answers_json": json.dumps(
                {f"stage{stage['n']}": request.form.getlist(f"stage{stage['n']}")
                 for stage in stages}
                | {"_ms": _elapsed_ms(request.form.get("elapsed_ms"))},
                ensure_ascii=False),
            "checklist_json": None, "evidence_url": "", "reflection_text": "",
            "points_awarded": 0, "submitted_at": now_iso(),
            "decided_at": "", "decided_by": "",
        })
        audit(g.user, "bridge_submit", "tasks", task_id,
              {"status": "crossed", "stages": len(stages)})
    return ok(passed=already_done, status="completed" if already_done else "crossed",
              already_done=already_done, detail={"stages": len(stages)},
              message_zh="橋鋪好了！請找領袖考核：背誦銘言、誓詞、規律，並講出日常生活怎樣實行。領袖在領袖帳戶按批准之後，第 5 項就完成。",
              message_en="The bridge holds! Now see your leader: recite the motto, the Promise and the Law, and say how you live them. Item 5 is finished once your leader approves it in the leader account.")


def _latest_record(st, user_id: str, task_id: str) -> dict | None:
    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == user_id and r.get("task_id") == task_id]
    if any(r.get("status") == "completed" for r in mine):
        return next(r for r in mine if r.get("status") == "completed")
    return mine[-1] if mine else None


@scout_routes.get("/tasks/<task_id>/status")
@scout_required
def task_status(task_id: str):
    """一個任務的最新狀態 —— 遊戲 2、3 的考核卡用它等領袖批准。

    `todo` nothing on file · `crossed` / `studied` the game is finished and the
    leader has not pressed approve yet · `completed` the tick is in. The assess
    card asks every few seconds; nothing here changes any data.
    """
    st = store()
    task = st.get("tasks", task_id)
    if not task:
        return fail(404, "task_not_found", "找不到任務", "Task not found")

    record = _latest_record(st, g.user["id"], task_id)
    status = str((record or {}).get("status") or "todo")
    return ok(status=status, decided_at=(record or {}).get("decided_at") or "",
              comment=(record or {}).get("leader_comment") or "")


# ── 遊戲 3：石壁山嶺 · 步操訓練場 (the drill ground, item 6) ────────────────

@scout_routes.get("/tasks/<task_id>/drill")
@scout_required
def task_drill(task_id: str):
    """第 6 項的步操訓練場 — the badge's third game, in two sections.

    Like the cave and the crossing, the whole thing runs in the browser (so it
    also plays inside the offline demo file) from the content in
    `content/member-badge/drill.json`. The route hands over every manual
    section and page, every line of interface text, and the stage lists for
    section 1 (hand signs) and section 2 (drill movements). Passing every
    required stage prompt is only the first half of game 3: the scout
    then sees the leader and performs the movements in person (考核); the leader
    approves it in the leader account. `POST /tasks/<id>/drill-submit` files the
    studying, and `GET /tasks/<id>/status` tells the assess card when the leader
    has approved.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["drill_ready"] or task.get("status") != "published":
        abort(404)
    if context["badge"].get("locked"):
        abort(403)
    manual = drill_manual()
    sections = []
    for section in manual["sections"]:
        moves = [m for m in (section.get("moves") or []) if (m.get("check") or {}).get("q_zh")]
        if moves:
            sections.append({**section, "moves": moves})
    if not sections:
        abort(404)

    # where this scout stands: a manual already studied (waiting on the code),
    # or the item already finished. The game opens straight onto the assess
    # card in the first case, so the code can be typed without re-reading.
    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    completed_now = any(r.get("status") == "completed" for r in mine)
    studied_now = not completed_now and any(r.get("status") == "studied" for r in mine)
    onward = _journey_next(g.user, task)

    scenes = {
        **manual,
        "task_id": task_id,
        # the manual's half-read answers live in this browser, keyed by the
        # scout who earned them — a shared tablet must not hand them on
        "user_id": g.user["id"],
        "sections": sections,
        "labels": manual.get("labels") or {},
        "assess": manual.get("assess") or {},
        "studied_card": manual.get("studied") or {},
        "submit_url": url_for("scout_routes.drill_submit", task_id=task_id),
        "status_url": url_for("scout_routes.task_status", task_id=task_id),
        "badge_url": url_for("scout_routes.badge_detail", badge_id=task["badge_id"]),
        "move_total": len(drill_required_moves({**manual, "sections": sections})),
        "studied_now": studied_now,
        "completed_now": completed_now,
        "next_game": ({"name_zh": onward["name_zh"], "name_en": onward["name_en"],
                       "url": _game_url(onward["task"], onward["kind"])}
                      if onward else None),
    }
    config = context["task"].get("config_json") or {}
    config = json.loads(config) if isinstance(config, str) else config
    return render_template(
        "scout/drill.html",
        task=context["task"], badge=context["badge"],
        manual=scenes, scene_json=json.dumps(scenes, ensure_ascii=False),
        art_names=drill_images(manual),
        badge_url=scenes["badge_url"],
        studied_now=studied_now,
        # the item's own revision links (the leader's drill resources)
        links=[row for row in (config.get("links") or []) if row.get("url")],
    )


@scout_routes.post("/tasks/<task_id>/drill-submit")
@scout_required
def drill_submit(task_id: str):
    """Every required stage answered — the manual is studied, not yet done.

    The record goes in as `studied`: the browser posts every movement's chosen
    answer and the server re-checks each one against `drill.json`, so the
    approval cannot be reached without the learning. Item 6 is cleared only
    when the leader has seen the movements performed and pressed approve in
    the leader account.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["drill_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")
    manual = drill_manual()

    answers: dict[str, int] = {}
    wrong: list[str] = []
    for move in drill_required_moves(manual):
        check = move.get("check") or {}
        given = as_int_or(request.form.get(f"check_{move['id']}"), None)
        if given is not None and given == check.get("answer"):
            answers[move["id"]] = given
            continue
        wrong.append(f"{move.get('title_zh') or move['id']}")

    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    already_done = any(r.get("status") == "completed" for r in mine)
    already_studied = any(r.get("status") == "studied" for r in mine)

    if wrong and not already_done and not already_studied:
        return fail(400, "drill_incomplete",
                    "還有自查題未答對（" + "、".join(wrong[:3]) + ("…" if len(wrong) > 3 else "")
                    + "）。讀完要點再答一次。",
                    "Some checks are not answered right yet — read the points and try again.")
    if not already_done and not already_studied:
        st.insert("progress_records", {
            "user_id": g.user["id"], "badge_id": task.get("badge_id"), "task_id": task_id,
            "attempt_no": len(mine) + 1, "status": "studied", "score": None,
            "leader_comment": "",
            "answers_json": json.dumps(
                {**answers, "_ms": _elapsed_ms(request.form.get("elapsed_ms"))},
                ensure_ascii=False),
            "checklist_json": None, "evidence_url": "", "reflection_text": "",
            "points_awarded": 0, "submitted_at": now_iso(),
            "decided_at": "", "decided_by": "",
        })
        audit(g.user, "drill_submit", "tasks", task_id,
              {"status": "studied", "moves": len(answers)})
    return ok(passed=already_done, status="completed" if already_done else "studied",
              already_done=already_done, detail={"moves": len(answers)},
              message_zh="手冊讀完了！請找領袖親身考核：做出各個動作與集隊手號。領袖在領袖帳戶按批准之後，第 6 項就完成。",
              message_en="The manual is learned! Now see your leader and perform the movements and hand signs in person. Item 6 is finished once your leader approves it in the leader account.")


FLAG_ART = ["valley", "flag-national", "flag-regional", "emblem-national", "emblem-regional"]


@scout_routes.get("/tasks/<task_id>/flag")
@scout_required
def task_flag(task_id: str):
    """第 7 至 10 項的溪谷旗桿 — the badge's fourth game.

    Like the other games it runs entirely in the browser (so it also plays
    inside the offline demo file) from `content/member-badge/ceremony-bank.json`.
    The route hands over the seven stations and the answer to each question:
    the actions are the game, and the paper is what the leader already set.
    Passing the mark files items 7, 8, 9 and 10 together.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["flag_ready"] or task.get("status") != "published":
        abort(404)
    if context["badge"].get("locked"):
        abort(403)
    bank = ceremony()
    if not bank.get("stations"):
        abort(404)

    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    cleared_now = any(r.get("status") == "completed" for r in mine)
    onward = _journey_next(g.user, task)

    # the browser plays the questions, so it must know which answer is right;
    # the server checks the same key again on submit, so a guessed post fails
    scenes = {
        "task_id": task_id,
        "stations": bank["stations"],
        "intro": bank.get("intro") or [],
        "ending": bank.get("ending") or [],
        "total": bank.get("total", 30),
        "note_zh": bank.get("note_zh", ""),
        "note_en": bank.get("note_en", ""),
        "submit_url": url_for("scout_routes.flag_submit", task_id=task_id),
        "badge_url": url_for("scout_routes.badge_detail", badge_id=task["badge_id"]),
        "cleared_now": cleared_now,
        "next_game": ({"name_zh": onward["name_zh"], "name_en": onward["name_en"],
                       "url": _game_url(onward["task"], onward["kind"])}
                      if onward else None),
    }
    config = context["task"].get("config_json") or {}
    config = json.loads(config) if isinstance(config, str) else config
    return render_template(
        "scout/flag.html",
        task=context["task"], badge=context["badge"],
        scene_json=json.dumps(scenes, ensure_ascii=False),
        art_names=FLAG_ART,
        badge_url=scenes["badge_url"],
        cleared_now=cleared_now,
        links=[row for row in (config.get("links") or []) if row.get("url")],
    )


def _flag_siblings(st, task: dict) -> list[dict]:
    """Items 8, 9 and 10 — cleared by the same ceremony as item 7."""
    return [row for row in st.list("tasks")
            if row.get("badge_id") == task.get("badge_id")
            and str(row.get("code") or "") in ("M08", "M09", "M10")]


@scout_routes.post("/tasks/<task_id>/flag-submit")
@scout_required
def flag_submit(task_id: str):
    """The ceremony is over — re-check all 30 answers, then file the items.

    The browser's score is never trusted: every answer is checked again
    against `ceremony-bank.json`. The ceremony is finished only when every
    question is answered right — the story teaches first, and a miss sends
    the scout back to that line. Finishing completes items 7 to 10 together.
    A replay after that changes nothing.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["flag_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")

    questions = ceremony_questions()
    correct = 0
    given: dict[str, int] = {}
    for question in questions:
        choice = as_int_or(request.form.get(question["id"]), None)
        if choice is None:
            continue
        given[question["id"]] = choice
        if choice == question.get("answer"):
            correct += 1
    passed = len(questions) > 0 and len(given) == len(questions) and correct == len(questions)

    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    already = any(r.get("status") == "completed" for r in mine)

    if not passed and not already:
        return fail(400, "flag_unfinished",
                    "升旗禮還沒做完。筆記裡沒答對的，再做一次。",
                    "The ceremony is not finished. Do the lines you missed again.")
    if not already:
        record = st.insert("progress_records", {
            "user_id": g.user["id"], "badge_id": task.get("badge_id"), "task_id": task_id,
            "attempt_no": len(mine) + 1, "status": "completed", "score": correct,
            "leader_comment": "",
            "answers_json": json.dumps(
                {**given, "_ms": _elapsed_ms(request.form.get("elapsed_ms"))},
                ensure_ascii=False),
            "checklist_json": None, "evidence_url": "", "reflection_text": "",
            "points_awarded": 0, "submitted_at": now_iso(),
            "decided_at": "", "decided_by": "",
        })
        award_task_completion(st, user=g.user, task=task, badge=context["badge"],
                              record=record, awarded_by="auto")
        # the same paper covers items 8, 9 and 10, so they clear together
        for sibling in _flag_siblings(st, task):
            done = [r for r in st.list("progress_records")
                    if r.get("user_id") == g.user["id"] and r.get("task_id") == sibling["id"]
                    and r.get("status") == "completed"]
            if done:
                continue
            sibling_record = st.insert("progress_records", {
                "user_id": g.user["id"], "badge_id": task.get("badge_id"),
                "task_id": sibling["id"], "attempt_no": 1, "status": "completed",
                "score": correct, "leader_comment": "", "answers_json": None,
                "checklist_json": None, "evidence_url": "", "reflection_text": "",
                "points_awarded": 0, "submitted_at": now_iso(),
                "decided_at": "", "decided_by": "",
            })
            award_task_completion(st, user=g.user, task=sibling, badge=context["badge"],
                                  record=sibling_record, awarded_by="auto")
        audit(g.user, "flag_submit", "tasks", task_id,
              {"score": correct, "of": len(questions)})
    return ok(passed=True, status="completed", already_done=already,
              detail={"score": correct, "of": len(questions)},
              message_zh="旗已升到桿頂。第 7 至 10 項完成。",
              message_en="The flag is at the top. Items 7 to 10 are done.")


def _patrol_signer() -> URLSafeTimedSerializer:
    """Sign one patrol game's answer key so the roster can change freely."""
    return URLSafeTimedSerializer(current_app.secret_key, salt="patrol-run-v1")


@scout_routes.get("/tasks/<task_id>/patrol")
@scout_required
def task_patrol(task_id: str):
    """第 2 項的小隊名冊卡 — the badge's fifth game, on the seaward bluff.

    The cards are the scout's own patrol, read live from accounts and
    profiles: a member who joins appears at once, and the member whose
    profile is unfinished still shows on a card. The scout first flips
    through every card, then seats the patrol on the raft: each station's
    requirement is worded from a member's own facts, and every station
    right completes item 2. The seating plan is signed into the
    run token, so the browser only ever sees the requirements.
    """
    from ..patrol_game import build_raft, patrol_members, unit_roster

    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["patrol_ready"] or task.get("status") != "published":
        abort(404)
    if context["badge"].get("locked"):
        abort(403)

    # Read the patrol as it is now, not as a cached read remembers it: a
    # member added or a profile edited moments ago must be matched by the
    # cards, the board and the raft on this very load.
    st.refresh("users", "profiles")
    members = patrol_members(st, g.user)
    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    cleared_now = any(r.get("status") == "completed" for r in mine)
    onward = _journey_next(g.user, task)

    # any patrol with at least one other member can play: the board, the
    # cards and the raft all size themselves to the patrol, small or large
    playable = len(members) >= 2
    raft: list = []
    crew: list = []
    board: list = []
    run_key = ""
    if playable:
        import time as _time

        seed = int(_time.time()) % 100000
        raft, key, crew = build_raft(members, g.user["id"], seed=seed)
        board = unit_roster(st, seed=seed + 1)
        run_key = _patrol_signer().dumps({
            "task": task_id, "scout": g.user["id"], "key": key,
            "roster": [m["id"] for m in members]})

    from .profile_routes import load_profile as _load_profile
    my_profile = _load_profile(st, g.user["id"])
    scenes = {
        "task_id": task_id,
        "position_url": url_for("scout_routes.patrol_position", task_id=task_id),
        "position_options": my_profile.get("position_options") or [],
        "position_descriptions": {name: list(pair) for name, pair in
                                   (my_profile.get("position_descriptions") or {}).items()},
        "my_position_choice": my_profile.get("position_choice") or "",
        "my_position_other": my_profile.get("position_other") or "",
        "my_position_zh": my_profile.get("position_zh") or "",
        "patrol_zh": patrol_label(g.user.get("patrol") or "")["zh"],
        "patrol_en": patrol_label(g.user.get("patrol") or "")["en"],
        "members": members,
        "raft": raft,
        "crew": crew,
        "roster_board": board,
        "roster_size": len(members),
        "stage1_url": url_for("scout_routes.patrol_stage1", task_id=task_id),
        "run_key": run_key,
        "playable": playable,
        "pass_score": 100,
        "submit_url": url_for("scout_routes.patrol_submit", task_id=task_id),
        "badge_url": url_for("scout_routes.badge_detail", badge_id=task["badge_id"]),
        "cleared_now": cleared_now,
        "next_game": ({"name_zh": onward["name_zh"], "name_en": onward["name_en"],
                       "url": _game_url(onward["task"], onward["kind"])}
                      if onward else None),
    }
    return render_template(
        "scout/patrol.html",
        task=context["task"], badge=context["badge"],
        scene_json=json.dumps(scenes, ensure_ascii=False),
        badge_url=scenes["badge_url"],
        cleared_now=cleared_now,
    )


@scout_routes.post("/tasks/<task_id>/patrol-stage1")
@scout_required
def patrol_stage1(task_id: str):
    """Stage 1: pick the whole patrol off the wooden board.

    The board carries every scout in the unit by name only. The signed
    run token holds the patrol's ids, so the check is the server's: the
    exact patrol — nobody missing, nobody extra — opens stage 2. A wrong
    pick is answered with counts only, never with names.
    """
    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["patrol_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")

    try:
        run = _patrol_signer().loads(request.form.get("run_key") or "", max_age=7200)
    except BadSignature:
        return fail(400, "patrol_expired", "這一局已過期。請重新開始遊戲。",
                    "This game has expired. Please start the game again.")
    if run.get("task") != task_id or run.get("scout") != g.user["id"]:
        return fail(400, "patrol_expired", "這一局已過期。請重新開始遊戲。",
                    "This game has expired. Please start the game again.")
    roster = {str(v) for v in (run.get("roster") or [])}
    chosen = {str(v) for v in request.form.getlist("members") if v}
    right = len(chosen & roster)
    extra = len(chosen - roster)
    missing = len(roster) - right
    if chosen and chosen == roster:
        return ok(passed=True,
                  detail={"right": right, "extra": 0, "missing": 0},
                  message_zh="全隊都找齊了。可以進入第二階段，安排木筏崗位。",
                  message_en="The whole patrol is found. Stage 2 is open: seat the raft.")
    return fail(400, "patrol_roster",
                f"選對了 {right} 人；有 {extra} 人不是你的小隊成員；還欠 {missing} 人。再看一次成員卡，重新選擇。",
                f"{right} right; {extra} not in your patrol; {missing} still missing. "
                "Look at the member cards again, then choose once more.",
                detail={"right": right, "extra": extra, "missing": missing})


@scout_routes.post("/tasks/<task_id>/patrol-position")
@scout_required
def patrol_position(task_id: str):
    """Game 5's last step, deciding your 職位: with the raft seated, the
    scout talks it over with the patrol (in real life), then picks their
    position here. It is saved to their profile, and the game cannot be
    finished without one. The reply carries a fresh scene for the next
    load — the browser keeps the seating it has just had graded and
    sends it once more to finish.
    """
    from ..patrol_game import build_raft, patrol_members, unit_roster
    from .profile_routes import (OTHER_VALUE, POSITION_DESC_MAX,
                                 _canonical_position, _picked_single,
                                 _position_desc_missing, _position_options,
                                 _rank_change_blocked,
                                 _remember_custom_position)

    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["patrol_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")

    position = _picked_single(request.form, "position_choice", "position_other",
                              _position_options(st))
    if position is None:
        return fail(400, "profile_position",
                    "請先和隊員商量，選擇你的職位；揀「其他」的話，請寫明是甚麼職位。",
                    "Talk it over with your patrol and pick your position — "
                    "and if you pick Other, write what it is.")
    if _rank_change_blocked(st, g.user["id"], position):
        return fail(400, "profile_position_rank",
                    "隊長、副隊長、團隊長等職位由領袖委任，不可以自己揀；如需委任或更改，請找領袖。",
                    "Patrol leader and deputy roles are appointed by the leader — "
                    "you cannot pick one yourself. Please ask your leader.")
    position_desc = str(request.form.get("position_desc") or "").strip()
    if len(position_desc) > POSITION_DESC_MAX:
        return fail(400, "profile_position_desc", "職位描述太長，請寫短一點。",
                    "That description is too long — please keep it shorter.")
    if _position_desc_missing(st, str(request.form.get("position_choice") or ""),
                              position, position_desc):
        return fail(400, "profile_position_desc",
                    "這是一個新職位——請寫低這個職位要負責甚麼。",
                    "This is a new position — please write what this role has to do.")
    patch = {"position": _canonical_position(position), "updated_at": now_iso()}
    if st.get("profiles", g.user["id"]):
        st.update("profiles", g.user["id"], patch)
    else:
        st.insert("profiles", {"user_id": g.user["id"], **patch})
    if str(request.form.get("position_choice") or "") == OTHER_VALUE:
        _remember_custom_position(st, position, position_desc)
    audit(g.user, "profile_update", "profiles", g.user["id"], {"visible": True})

    st.refresh("users", "profiles")
    members = patrol_members(st, g.user)
    import time as _time

    seed = int(_time.time()) % 100000
    raft, key, crew = build_raft(members, g.user["id"], seed=seed)
    scene = {
        "members": members,
        "raft": raft,
        "crew": crew,
        "roster_board": unit_roster(st, seed=seed + 1),
        "roster_size": len(members),
        "run_key": _patrol_signer().dumps({
            "task": task_id, "scout": g.user["id"], "key": key,
            "roster": [m["id"] for m in members]}),
    }
    from .profile_routes import load_profile as _load_profile
    mine = _load_profile(st, g.user["id"])
    return ok(position=patch["position"],
              position_options=mine.get("position_options") or [],
              position_descriptions={name: list(pair) for name, pair in
                                     (mine.get("position_descriptions") or {}).items()},
              my_position_choice=mine.get("position_choice") or "",
              my_position_other=mine.get("position_other") or "",
              scene=scene,
              message_zh="職位決定了，木筏出發！",
              message_en="Position decided — the raft sets off!")


@scout_routes.post("/tasks/<task_id>/patrol-submit")
@scout_required
def patrol_submit(task_id: str):
    """Grade the raft seating again on the server, then file item 2.

    The browser's seating is never trusted: the signed run token carries
    the plan, and every station must hold the right member. A miss is
    not a lock-out and earns no hint — not even a count: the scout
    checks the member cards and re-seats the raft.
    """
    from ..patrol_game import grade

    st = store()
    task = st.get("tasks", task_id)
    context = _task_context(g.user, task_id) if task else None
    if not context or not context["patrol_ready"] or task.get("status") != "published":
        return fail(404, "task_not_found", "找不到遊戲", "Game not found")
    if context["badge"].get("locked"):
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")

    try:
        run = _patrol_signer().loads(request.form.get("run_key") or "", max_age=7200)
    except BadSignature:
        return fail(400, "patrol_expired", "這一局已過期。請重新開始遊戲。",
                    "This game has expired. Please start the game again.")
    if run.get("task") != task_id or run.get("scout") != g.user["id"]:
        return fail(400, "patrol_expired", "這一局已過期。請重新開始遊戲。",
                    "This game has expired. Please start the game again.")
    key = run.get("key") or {}
    given = {qid: request.form.get(qid) or "" for qid in key}
    correct, total = grade(key, given)
    percent = (correct * 100 // total) if total else 0
    passed = total > 0 and correct == total

    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == g.user["id"] and r.get("task_id") == task_id]
    already = any(r.get("status") == "completed" for r in mine)

    if passed:
        # the last step of the game: the raft is seated, but it cannot
        # set off — and item 2 is not filed — until the scout has
        # decided their own 職位 with the patrol. Nothing is recorded
        # yet; the browser keeps the seating and sends it again once
        # the position is saved.
        from .profile_routes import load_profile as _load_profile
        if not str(_load_profile(st, g.user["id"]).get("position") or "").strip():
            return ok(passed=False, need_position=True,
                      detail={"score": correct, "of": total, "percent": percent},
                      message_zh="木筏已經坐穩！最後一步：和隊員商量，決定你的職位，木筏便可出發。",
                      message_en="The raft is seated! Last step: talk it over with your "
                                 "patrol and decide your position, and the raft can set off.")
    if not passed:
        # no hints: the reply does not say which stations are wrong, or
        # how many — the scout re-reads the cards and seats everyone again
        return fail(400, "patrol_short",
                    "木筏還未坐穩：有崗位安排不正確。請查看成員卡，重新安排每一位成員，再試一次。",
                    "The raft is not seated yet: a station is holding the wrong member. Check the member cards, seat everyone again, and try once more.")
    if not already:
        record = st.insert("progress_records", {
            "user_id": g.user["id"], "badge_id": task.get("badge_id"), "task_id": task_id,
            "attempt_no": len(mine) + 1, "status": "completed", "score": percent,
            "leader_comment": "",
            "answers_json": json.dumps(
                {**given, "_ms": _elapsed_ms(request.form.get("elapsed_ms"))},
                ensure_ascii=False),
            "checklist_json": None, "evidence_url": "", "reflection_text": "",
            "points_awarded": 0, "submitted_at": now_iso(),
            "decided_at": "", "decided_by": "",
        })
        award_task_completion(st, user=g.user, task=task, badge=context["badge"],
                              record=record, awarded_by="auto")
        audit(g.user, "patrol_submit", "tasks", task_id,
              {"score": correct, "of": total, "percent": percent})
    return ok(passed=True, status="completed", already_done=already,
              detail={"score": correct, "of": total, "percent": percent},
              message_zh="全隊按崗位登上木筏，木筏離開小島。第 2 項完成。",
              message_en="Everyone is at their station and the raft leaves the island. Item 2 is done.")


@scout_routes.post("/tasks/<task_id>/submit")
@scout_required
def submit(task_id: str):
    st = store()
    user = g.user
    task = st.get("tasks", task_id)
    if not task:
        return fail(404, "task_not_found", "找不到任務", "Task not found")

    # A draft task is not part of any scout's path, but the scout may still hold
    # an old link to it — tell them plainly instead of pretending it is missing.
    if task.get("status") != "published":
        return fail(403, "task_not_published", "此任務尚未開放", "This task is not open yet")

    progress = progress_for(st, user["id"])
    badge = next((b for b in progress["badges"] if b["id"] == task.get("badge_id")), None)
    decorated = next((t for t in (badge or {}).get("tasks", []) if t["id"] == task_id), None)
    if not decorated:
        return fail(404, "task_not_found", "找不到任務", "Task not found")
    if badge and badge["locked"]:
        return fail(403, "badge_locked", "請先完成上一個進度性獎章", "Finish the earlier award first")
    if _is_badge_cave_task(task, badge):
        # No second exam: all item-4 credits come from playing the cave.
        return fail(403, "play_the_cave", "第 4 項請在第一個區域完成山洞遊戲，不需要另做試卷。",
                    "Play the cave in area one to finish item 4; no separate paper is needed.")
    if _is_badge_bridge_task(task, badge):
        return fail(403, "play_the_bridge",
                    "第 5 項請在第二個區域完成渡口遊戲：過橋後找領袖考核（背誦及講解規律），領袖批准即完成。",
                    "Cross the river in area two to finish item 5: after the crossing, see your leader for the check — their approval finishes it.")
    if _is_badge_drill_task(task, badge):
        # No paper for item 6 either: the drill ground files the studying, and
        # the leader approves it after watching the movements in person.
        return fail(403, "play_the_drill",
                    "第 6 項請在第三個區域完成步操訓練場：學完找領袖親身考核，領袖批准即完成。",
                    "Play the drill ground in area three to finish item 6: study the manual, perform it for your leader — their approval finishes it.")
    if _is_badge_flag_task(task, badge) or (
            badge and badge.get("code") == "SC-01" and str(task.get("code") or "") in ("M08", "M09", "M10")):
        return fail(403, "play_the_flag",
                    "第 7 至 10 項請在溪谷旗桿完成：先讀筆記，再自己做升旗禮，做完即完成。",
                    "Finish items 7 to 10 at the valley flagpole: read the notebook, then perform the ceremony. Finishing it clears them.")
    if _is_badge_patrol_task(task, badge):
        return fail(403, "play_the_patrol",
                    "第 2 項請在第五個區域完成小隊名冊卡：先翻開成員卡，再玩配對遊戲，每個崗位都安排正確即完成。",
                    "Finish item 2 with the patrol cards in area five: flip through the member cards, then seat every station correctly in the matching game.")

    mine = [r for r in st.list("progress_records")
            if r.get("user_id") == user["id"] and r.get("task_id") == task_id]
    if any(r.get("status") == "completed" for r in mine):
        return fail(409, "already_done", "此任務已完成", "Already completed")
    if any(r.get("status") == "pending" for r in mine):
        return fail(409, "awaiting_review", "已提交，等待領袖核實", "Already submitted — waiting for a leader")

    body = request.get_json(silent=True) or {}
    form = request.form
    answers = body.get("answers")
    if answers is None and task.get("type") == "quiz":
        config = json.loads(task.get("config_json") or "{}") if isinstance(task.get("config_json"), str) else (task.get("config_json") or {})
        answers = [request.form.get(f"q{i}") for i in range(len(config.get("questions") or []))]
    checklist = body.get("checklist")
    if checklist is None and task.get("type") == "checklist":
        config = json.loads(task.get("config_json") or "{}") if isinstance(task.get("config_json"), str) else (task.get("config_json") or {})
        checklist = [bool(request.form.get(f"item{i}")) for i in range(len(config.get("items") or []))]

    submission = {
        "answers": answers,
        "checklist": checklist,
        "evidence_url": (body.get("evidence_url") or form.get("evidence_url") or "").strip(),
        # a reflection has its own box; a 領袖考核 item has "notes" — both land in
        # the one free-text column so the leader reads it in the review queue
        "reflection_text": (body.get("reflection_text") or form.get("reflection_text")
                            or body.get("notes") or form.get("notes") or "").strip(),
    }
    evaluation = evaluate_submission(task, submission, st.settings())
    attempt_no = len(mine) + 1

    record = st.insert("progress_records", {
        "user_id": user["id"], "badge_id": task.get("badge_id"), "task_id": task_id,
        "attempt_no": attempt_no, "status": evaluation["status"], "score": evaluation.get("score") or 0,
        "answers_json": json.dumps(submission["answers"], ensure_ascii=False) if submission["answers"] is not None else None,
        "checklist_json": json.dumps(submission["checklist"], ensure_ascii=False) if submission["checklist"] is not None else None,
        "evidence_url": submission["evidence_url"], "reflection_text": submission["reflection_text"],
        "leader_comment": "", "points_awarded": 0, "submitted_at": now_iso(),
        "decided_at": now_iso() if evaluation["auto_award"] else "",
        "decided_by": "auto" if evaluation["auto_award"] else "",
    })

    events: list[dict] = []
    if evaluation["auto_award"]:
        result = award_task_completion(st, user=user, task=task, badge=badge, record=record, awarded_by="auto")
        events = result["events"]
    audit(user, "submit_task", "tasks", task_id, {"status": evaluation["status"], "score": evaluation.get("score")})

    fresh = progress_for(st, user["id"])
    if wants_json():
        return ok(
            record_id=record["id"], status=evaluation["status"], score=evaluation.get("score"),
            passed=evaluation["auto_award"], feedback_zh=evaluation["feedback_zh"],
            feedback_en=evaluation["feedback_en"], detail=evaluation.get("detail") or {},
            events=events,
            progress={"overall": fresh["overall"], "stats": fresh["stats"],
                      "badges": [{"id": b["id"], "percent": b["percent"], "earned": b["earned"],
                                  "locked": b["locked"], "tasks_done": b["tasks_done"],
                                  "tasks_total": b["tasks_total"]} for b in fresh["badges"]]},
        )

    flash({"kind": "success" if evaluation["status"] == "completed" else "warn",
           "zh": evaluation["feedback_zh"], "en": evaluation["feedback_en"],
           "events": events}, "result")
    # `?done=`/`?redo=` carries the same news in the URL, so it still shows up
    # where cookies are refused (the preview iframe).
    if evaluation["status"] == "completed":
        return redirect(url_for("scout_routes.badges", done=task_id))
    return redirect(url_for("scout_routes.task_player", task_id=task_id, redo=1))


# ── creating your own password (asked once, on the way in) ──────────────────

@scout_routes.get("/welcome")
@scout_required
def welcome():
    """Mandatory first-entry step: password AND contact email before Home.

    A scout with no password enters without typing one; a leader's temporary
    password is checked at the door. Both routes finish setup here. Existing
    accounts that completed setup are redirected to their home page.
    """
    if not needs_first_time(g.user):
        return redirect(url_for("scout_routes.home"))
    return render_template("auth/welcome.html",
                           patrol=g.user.get("patrol") or "",
                           patrol_label=patrol_label(g.user.get("patrol") or ""),
                           scout=public_user(g.user),
                           email=g.user.get("email") or "",
                           err=request.args.get("err", ""))


@scout_routes.post("/welcome")
@scout_required
def save_password():
    """Complete onboarding atomically; neither field may be omitted."""
    from ..auth import set_password, valid_email

    if not needs_first_time(g.user):
        if wants_json():
            return fail(409, "setup_complete", "帳戶已完成設定。", "This account is already set up.")
        return redirect(url_for("scout_routes.home"))
    st = store()
    form = request.form if not request.is_json else (request.get_json(silent=True) or {})
    password = (form.get("password") or "").strip()
    confirm = (form.get("confirm") or "").strip()
    email = (form.get("email") or "").strip()

    if len(password) < 6:
        return _setup_problem("密碼最少 6 個字", "Password must be at least 6 characters", "short")
    if password != confirm:
        return _setup_problem("兩次輸入的密碼不同", "The two passwords do not match", "mismatch")
    if not email:
        return _setup_problem("請填寫聯絡電郵", "Enter a contact email address", "missing_email")
    if not valid_email(email):
        return _setup_problem("電郵格式不正確", "That email address looks wrong", "email")

    set_password(st, g.user, password, email)
    audit(g.user, "first_time_password", "users", g.user["id"])

    if wants_json():
        return ok(message_zh="密碼及電郵已設定！下次登入就用這個密碼。",
                  message_en="Password and email saved! Use your new password next time.")
    flash({"kind": "success", "celebrate": True,
           "zh": "🎉 密碼及電郵已設定！下次登入時，輸入這個密碼就可以進來。",
           "en": "🎉 Password and email saved! Next time, sign in with your new password."}, "result")
    return redirect(url_for("scout_routes.home", ok="password"))


def _setup_problem(zh: str, en: str, code: str = "short"):
    if wants_json():
        return fail(400, "bad_email" if code in {"missing_email", "email"} else "bad_password", zh, en)
    flash({"kind": "warn", "zh": zh, "en": en}, "result")
    return redirect(url_for("scout_routes.welcome", err=code))


# ── evidence upload ─────────────────────────────────────────────────────────

@scout_routes.post("/upload")
@scout_required
def upload():
    """Accepts a data-URL (JSON) or a real file post; returns a link either way."""
    st = store()
    if not (st.settings_cached().get("feature_flags") or {}).get("evidence_upload", True):
        return fail(403, "upload_disabled", "上載功能未開放", "Uploads are disabled")

    data: bytes
    name, mime_type = "", ""
    if request.files.get("file"):
        blob = request.files["file"]
        name, mime_type = blob.filename or "evidence.jpg", blob.mimetype or "image/jpeg"
        data = blob.read()
    else:
        body = request.get_json(silent=True) or {}
        name = body.get("filename") or "evidence.jpg"
        mime_type = body.get("mimeType") or ""
        data_url = str(body.get("dataUrl") or "")
        if not data_url.startswith("data:") or ";base64," not in data_url:
            return fail(400, "bad_data", "檔案格式不正確", "Invalid file data")
        header, _, encoded = data_url.partition(";base64,")
        mime_type = mime_type or header[5:]
        import base64

        try:
            data = base64.b64decode(encoded)
        except Exception:
            return fail(400, "bad_data", "檔案格式不正確", "Invalid file data")
        if not mime_type.startswith("image/"):
            return fail(400, "bad_data", "只可上載相片", "Images only")

    if len(data) > 5 * 1024 * 1024:
        return fail(413, "too_big", "檔案不可超過 5MB", "File must be under 5MB")

    uploaded = st.upload_file(name=name, mime_type=mime_type, data=data)
    audit(g.user, "upload_evidence", "users", g.user["id"], {"stored": uploaded.get("stored")})
    return ok(url=uploaded["url"], id=uploaded["id"], stored=uploaded.get("stored"))


def _not_open_yet(zh: str, en: str):
    """A page the unit has not switched on yet: go home and say so.

    The feature flags in 設定 decide which extras are live; this keeps a
    half-finished corner from being reachable by typing its URL.
    """
    flash({"kind": "warn", "zh": f"{zh}未開放 — 領袖可在設定中開啟。",
           "en": f"{en} is not open yet — a leader can switch it on in Settings."}, "result")
    return redirect(url_for("scout_routes.home"))


# ── 獎品 (the only place points are shown) ──────────────────────────────────

@scout_routes.get("/rewards")
@scout_required
def rewards():
    st = store()
    if not (st.settings_cached().get("feature_flags") or {}).get("redeem", False):
        return _not_open_yet("獎品", "Rewards")
    user = g.user
    summary = points_summary(st, user["id"])
    items = []
    for reward in st.list("rewards"):
        if reward.get("active") is False:
            continue
        cost = int(float(reward.get("points_cost") or 0))
        items.append({
            **reward, "points_cost": cost,
            "affordable": summary["balance"] >= cost,
            "short_by": max(0, cost - summary["balance"]),
            "stock": reward.get("stock"),
        })
    items.sort(key=lambda r: r["points_cost"])
    return render_template("scout/rewards.html", summary=summary, rewards=items,
                           redemption_enabled=bool((st.settings_cached().get("feature_flags") or {}).get("redeem")))


# ── 紀錄 (old address) ──────────────────────────────────────────────────────
# 我的紀錄 is now 我的個人檔案: the profile page carries the progress
# overview, so old bookmarks land there instead of on a separate timeline.

@scout_routes.get("/history")
@scout_required
def history():
    return redirect(url_for("profile_routes.page"))


# ── 龍虎榜 ─────────────────────────────────────────────────────────────────

@scout_routes.get("/leaderboard")
@scout_required
def leaderboard_page():
    st = store()
    settings = st.settings_cached()
    if not (settings.get("feature_flags") or {}).get("leaderboard", False):
        return _not_open_yet("龍虎榜", "Leaderboard")

    period = request.args.get("period", "all")
    scope = request.args.get("scope", "unit")
    patrol = request.args.get("patrol", "")
    from ..engine import leaderboard_sections

    boards = leaderboard_sections(st, scope=scope, patrol=patrol, period=period,
                                  current_user_id=g.user["id"])
    # the scout's own place on each board: three game mini-ranks + points + badges
    mine = boards["mine"]
    return render_template("scout/leaderboard.html", disabled=False, boards=boards, mine=mine,
                           columns=boards["columns"], period=period, scope=scope, patrol=patrol,
                           patrols=settings.get("patrols") or [])


# ── JSON views the game layer uses to refresh itself ───────────────────────

@scout_routes.get("/api/me")
@scout_required
def api_me():
    st = store()
    progress = progress_for(st, g.user["id"])
    return ok(user=public_user(g.user), stats=progress["stats"], overall=progress["overall"],
              badges=[{"id": b["id"], "code": b["code"], "title_zh": b["title_zh"], "title_en": b["title_en"],
                       "emoji": b["emoji"], "image_url": b["image_url"], "color": b["color"],
                       "percent": b["percent"], "earned": b["earned"], "locked": b["locked"],
                       "tasks_done": b["tasks_done"], "tasks_total": b["tasks_total"]} for b in progress["badges"]])


@scout_routes.get("/api/me/progress")
@scout_required
def api_progress():
    st = store()
    progress = progress_for(st, g.user["id"])
    return ok(stats=progress["stats"], overall=progress["overall"],
              badges=progress["badges"], suggestions=build_suggestions(st, g.user, progress))


@scout_routes.get("/api/me/points-summary")
@scout_required
def api_points():
    return ok(**points_summary(store(), g.user["id"]))


@scout_routes.get("/api/tasks/next")
@scout_required
def api_next_task():
    st = store()
    progress = progress_for(st, g.user["id"])
    nxt = progress["overall"]["next_task"]
    return ok(next=nxt, overall=progress["overall"])


@scout_routes.get("/api/leaderboard")
@scout_required
def api_leaderboard():
    from ..engine import leaderboard_sections

    st = store()
    boards = leaderboard_sections(st, scope=request.args.get("scope", "unit"),
                                  patrol=request.args.get("patrol", ""),
                                  period=request.args.get("period", "all"),
                                  current_user_id=g.user["id"])
    # the old shape (one ranked list) is kept for anything still reading it
    from ..engine import leaderboard

    board = leaderboard(st, scope=request.args.get("scope", "unit"),
                        patrol=request.args.get("patrol", ""),
                        period=request.args.get("period", "all"),
                        current_user_id=g.user["id"])
    return ok(**board, boards=boards)
