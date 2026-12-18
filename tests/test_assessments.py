"""The specialty badge track stays separate from progressive awards.

Leaders own the published catalogue and checklist; scouts file their completed
checklist and a leader records the decision. No points or ladder progress is
changed by this second track.
"""
from __future__ import annotations

from scout import engine
from scout.assessments import catalog


from pathlib import Path
def _item(store, item_id="specialty-camper"):
    catalog(store)
    return store.get("assessment_items", item_id)


def _edit_item(leader, item, *, criteria="能起營\n能收營", status="published"):
    return leader.post(f"/leader/content/assessments/{item['id']}", data={
        "category": item.get("category", "specialty"),
        "title_zh": item.get("title_zh", "露營"),
        "title_en": item.get("title_en", "Camper"),
        "group_zh": item.get("group_zh", "技能組"),
        "group_en": item.get("group_en", "Pursuit"),
        "description_zh": item.get("description_zh", ""),
        "description_en": item.get("description_en", ""),
        "criteria_zh": criteria,
        "criteria_en": "Pitch a tent\nStrike a tent",
        "order_index": item.get("order_index", 1),
        "status": status,
        "emoji": item.get("emoji", "🎖️"),
    })


def test_assessment_hub_has_three_doors_and_keeps_the_award_ladder_separate(
        app, store, scout_client):
    before = engine.progress_for(store, scout_client.id)
    awards = scout_client.get("/badges")
    assert awards.status_code == 200
    assert "quest-map" in awards.get_data(as_text=True)

    response = scout_client.get("/assessments")
    assert response.status_code == 200
    hub = response.get_data(as_text=True)
    assert "獎章" in hub and 'data-assessment-destination="awards"' in hub
    assert "進度性獎章" in hub
    assert 'data-assessment-destination="specialty"' in hub
    assert 'data-assessment-destination="other"' in hub
    assert 'href="/badges' in hub
    assert 'href="/assessments/specialty' in hub
    assert 'href="/assessments/other' in hub

    specialty_page = scout_client.get("/assessments/specialty").get_data(as_text=True)
    assert "專科徽章" in specialty_page
    assert "露營" in specialty_page and "技能組" in specialty_page
    assert "待領袖設定要求" in specialty_page
    assert len(store.list("assessment_items")) >= 20

    after = engine.progress_for(store, scout_client.id)
    assert after["overall"]["percent"] == before["overall"]["percent"]
    assert after["stats"]["badges_done"] == before["stats"]["badges_done"]


def test_a_scout_cannot_submit_a_seeded_badge_until_requirements_are_added(
        app, store, scout_client):
    response = scout_client.post(
        "/badges/assessments/specialty-camper/submit",
        data={"criteria_done": ["c1"]},
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "assessment_not_ready"
    assert not store.list("assessment_records")


def test_checklist_requires_every_requirement_then_waits_for_leader_approval(
        app, store, scout_client, leader_client):
    item = _item(store)
    _edit_item(leader_client, item)

    incomplete = scout_client.post(
        f"/badges/assessments/{item['id']}/submit", data={"criteria_done": ["c1"]})
    assert incomplete.status_code == 400
    assert incomplete.get_json()["error"] == "assessment_incomplete"
    assert not store.list("assessment_records")

    before_ladder = engine.progress_for(store, scout_client.id)
    submitted = scout_client.post(
        f"/badges/assessments/{item['id']}/submit",
        data={"criteria_done": ["c1", "c2"], "notes": "已在營地實習"},
    )
    assert submitted.status_code == 200 and submitted.get_json()["status"] == "pending"
    record = store.get("assessment_records", submitted.get_json()["id"])
    assert record["status"] == "pending"
    assert record["notes"] == "已在營地實習"
    assert len(record["criteria_snapshot_json"]) == 2

    queue = leader_client.get("/leader/review").get_data(as_text=True)
    assert "專科徽章及其他考核待審批" in queue
    assert "能起營" in queue and "能收營" in queue
    assert "已在營地實習" in queue

    approved = leader_client.post(
        f"/leader/review/assessments/{record['id']}",
        data={"action": "approve", "comment": "示範通過"},
    )
    assert approved.status_code == 200 and approved.get_json()["ok"]
    decided = store.get("assessment_records", record["id"])
    assert decided["status"] == "completed"
    assert decided["decided_by"] == leader_client.id
    assert decided["leader_comment"] == "示範通過"

    after_ladder = engine.progress_for(store, scout_client.id)
    assert after_ladder["overall"]["percent"] == before_ladder["overall"]["percent"]
    assert after_ladder["stats"]["badges_done"] == before_ladder["stats"]["badges_done"]
    scout_page = scout_client.get("/assessments/specialty").get_data(as_text=True)
    assert "領袖已批核" in scout_page


def test_returned_checklist_can_be_resubmitted_and_decision_is_audited(
        app, store, scout_client, leader_client):
    item = _item(store)
    _edit_item(leader_client, item)
    submit = scout_client.post(
        f"/badges/assessments/{item['id']}/submit",
        data={"criteria_done": ["c1", "c2"]},
    )
    record_id = submit.get_json()["id"]
    returned = leader_client.post(
        f"/leader/review/assessments/{record_id}",
        data={"action": "reject", "comment": "請補上實習紀錄"},
    )
    assert returned.status_code == 200
    assert store.get("assessment_records", record_id)["status"] == "rejected"

    page = scout_client.get("/assessments/specialty").get_data(as_text=True)
    assert "請補上實習紀錄" in page
    again = scout_client.post(
        f"/badges/assessments/{item['id']}/submit",
        data={"criteria_done": ["c1", "c2"]},
    )
    assert again.status_code == 200
    assert len([row for row in store.list("assessment_records")
                if row.get("user_id") == scout_client.id and row.get("item_id") == item["id"]]) == 2

    history = leader_client.get("/leader/review?status=decided").get_data(as_text=True)
    assert "已退回" in history
    actions = [row.get("action") for row in store.list("audit_log")
               if row.get("entity") == "assessment_records"]
    assert "assessment_submit" in actions and "assessment_reject" in actions


def test_leader_can_add_and_publish_an_other_assessment_item(
        app, store, scout_client, leader_client):
    editor = leader_client.get("/leader/content").get_data(as_text=True)
    assert "專科徽章與其他考核項目" in editor
    assert "露營" in editor and "考核要求（中文，每項一行）" in editor

    response = leader_client.post("/leader/content/assessments", data={
        "category": "other", "title_zh": "繩結考核", "title_en": "Knot assessment",
        "group_zh": "其他考核", "group_en": "Other assessment",
        "description_zh": "按要求示範繩結。", "description_en": "Demonstrate the knots.",
        "criteria_zh": "完成平結\n完成接繩結", "criteria_en": "Tie a reef knot\nTie a sheet bend",
        "emoji": "🪢", "order_index": 1, "status": "published",
    })
    assert response.status_code == 200 and response.get_json()["ok"]
    item = next(row for row in store.list("assessment_items") if row.get("title_zh") == "繩結考核")
    page = scout_client.get("/assessments/other").get_data(as_text=True)
    assert "其他考核" in page and "繩結考核" in page

    submitted = scout_client.post(
        f"/badges/assessments/{item['id']}/submit",
        data={"criteria_done": ["c1", "c2"]},
    )
    assert submitted.status_code == 200
    assert store.get("assessment_records", submitted.get_json()["id"])["status"] == "pending"


def test_assessment_admin_validation_rejects_blank_or_unknown_category(leader_client):
    blank = leader_client.post("/leader/content/assessments", data={
        "category": "other", "title_zh": "", "status": "published"})
    assert blank.status_code == 400
    assert blank.get_json()["error"] == "assessment_form"

    bad_category = leader_client.post("/leader/content/assessments", data={
        "category": "not-a-category", "title_zh": "錯誤類別", "status": "published"})
    assert bad_category.status_code == 400


def test_child_protection_item_seeds_once_and_its_list_door_leads_to_the_task_page(
        app, store, scout_client):
    """The built-in 保護兒童章 ships with the code: it seeds conflict-safely,
    appears under 其他考核, and submits from its own task page — the bare
    checklist door only leads there and never files a record."""
    from scout.assessments import catalog
    first = [row for row in catalog(store) if row.get("id") == "child-protection-comic"]
    assert len(first) == 1
    item = first[0]
    assert item["category"] == "other" and item["status"] == "published"
    assert item["emoji"] == "🛡️" and len(item["criteria"]) == 3

    # a second catalogue pass must not duplicate the seed
    catalog(store)
    assert len([row for row in store.list("assessment_items")
                if row.get("id") == "child-protection-comic"]) == 1

    page = scout_client.get("/assessments/other").get_data(as_text=True)
    assert "保護兒童章" in page and "/assessments/child-protection" in page
    assert "開始任務" in page

    # the generic checklist door refuses: this item wants its task page
    reply = scout_client.post("/badges/assessments/child-protection-comic/submit",
                              data={"criteria_done": ["c1", "c2", "c3"]})
    assert reply.status_code == 409
    assert reply.get_json()["error"] == "assessment_task_page"
    assert not store.list("assessment_records")


def test_the_child_protection_task_page_runs_the_course_and_quiz(
        app, store, scout_client):
    response = scout_client.get("/assessments/child-protection")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    # the guided wizard: four steps, one page at a time — but the step rail
    # lives on the cover screen only, as an overview of the course
    assert "data-wizard" in page and "data-step-rail" in page
    assert (page.index('data-screen="start"') < page.index("data-step-rail")
            < page.index('data-screen="course"'))
    # hidden toggles really hide: .btn's display beats the UA [hidden] rule
    # unless the wizard opts out (regression: 完成本課 showed from slide 1)
    css = (Path(__file__).resolve().parent.parent / "static/styles.css").read_text(
        encoding="utf-8")
    assert ".child-protection [hidden] { display: none !important; }" in css
    assert "cp-star-drift" in css                # decorated quiz backdrop
    # course = five lessons; every one of the 33 slides appears exactly once
    assert page.count('data-lesson="') == 5
    for n in range(1, 34):
        assert page.count(f"slide-{n:02d}.png") == 1, n
    assert "deck.pdf" in page
    # the interactive quiz is built from the deck's own content, runs as a
    # mastery check (every question right), and hides the slide picture
    assert "data-quiz" in page
    assert "全部答對方可過關" in page
    assert "data-score-pass" not in page          # no more 8/10 pass mark
    assert "騙徒正是利用假身份欺騙他人" in page        # why-wrong reason for Q1
    assert "v === 'quiz' || v === 'sentences'" in page   # quiz + sentences drop the PPT picture
    assert "height: 132px" in css                # examples are big enough to read
    assert "wz-lightbox" in page                 # comics enlarge in-page, no 2nd tab
    assert "quiz-letter" in page                 # A/B/C/D badge letters
    assert "已答對" in page                        # mastery counter
    assert "排到隊尾" in page                      # wrong answers requeue at the back
    assert "cave-exit-overlay" in page           # leaving asks for confirmation
    assert "data-cp-leave" in page
    assert "data-cheer" in page                  # cave-style tap cheers
    assert "在網上認識的朋友，可能用假照片" in page          # quiz question (slide 7/10)
    assert "六步處理法的第一步是哪一步？" in page      # quiz question (slide 20)
    assert "2755 1122 防止虐待兒童會" in page          # quiz option (slide 23)
    # the eight-sentence step and the Gemini door
    assert page.count('data-sent="') == 6
    assert "6句" in page and "gemini.google.com/share/c7a6c378cd7c" in page
    # the two reference comics sit on the sentences screen
    assert "example-comic-1.jpg" in page and "example-comic-2.jpg" in page
    # the submission form: every criterion plus the artwork field
    assert 'name="criteria_done"' in page and 'name="comic"' in page
    # the deck itself ships as static assets the page really serves
    for name in ("slide-01.png", "slide-17.png", "slide-33.png", "deck.pdf",
                 "example-comic-1.jpg", "example-comic-2.jpg"):
        asset = scout_client.get(f"/static/img/assessments/child-protection/{name}")
        assert asset.status_code == 200, name


def test_the_comic_upload_waits_for_a_leader_and_survives_a_return(
        app, store, scout_client, leader_client):
    import io
    import pathlib
    uploads = pathlib.Path(store.driver.uploads_dir)

    # no artwork → no submission; artwork without the ticks → no submission
    bare = scout_client.post("/assessments/child-protection/submit",
                             data={"criteria_done": ["c1", "c2", "c3"]})
    assert bare.status_code == 400 and bare.get_json()["error"] == "comic_file"
    unticked = scout_client.post(
        "/assessments/child-protection/submit",
        data={"criteria_done": ["c1"],
              "comic": (io.BytesIO(b"%PDF-1.4 fake"), "comic.pdf")})
    assert unticked.status_code == 400
    assert unticked.get_json()["error"] == "assessment_incomplete"
    assert not store.list("assessment_records")

    def file_upload(name):
        return {"criteria_done": ["c1", "c2", "c3"],
                "comic": (io.BytesIO(b"\x89PNG comic bytes"), name)}

    submitted = scout_client.post("/assessments/child-protection/submit",
                                  data=file_upload("my-comic.png"))
    assert submitted.status_code == 200
    payload = submitted.get_json()
    assert payload["ok"] and payload["status"] == "pending"
    records = [row for row in store.list("assessment_records")
               if row.get("item_id") == "child-protection-comic"]
    assert len(records) == 1
    record = records[0]
    assert record["status"] == "pending"
    assert record["attachment_url"].startswith("/uploads/")
    assert record["attachment_name"] == "my-comic.png"
    assert len(record["checklist_json"]) == 3
    first_name = record["attachment_url"].rsplit("/", 1)[-1]
    assert (uploads / first_name).exists()

    # still waiting → a second filing is refused
    again = scout_client.post("/assessments/child-protection/submit",
                              data=file_upload("second.png"))
    assert again.status_code == 409

    # the leader sees the artwork in the review queue
    queue = leader_client.get("/leader/review").get_data(as_text=True)
    assert "保護兒童章" in queue and "作品" in queue and first_name in queue

    # sent back with a comment → the scout may hand in a new version
    returned = leader_client.post(f"/leader/review/assessments/{record['id']}",
                                  data={"action": "reject", "comment": "漫畫只得4格，請補做8格"})
    assert returned.status_code == 200
    assert store.get("assessment_records", record["id"])["status"] == "rejected"

    resubmitted = scout_client.post("/assessments/child-protection/submit",
                                    data=file_upload("my-comic-v2.png"))
    assert resubmitted.status_code == 200
    records = [row for row in store.list("assessment_records")
               if row.get("item_id") == "child-protection-comic"]
    assert len(records) == 2
    latest = next(row for row in records if row.get("attachment_name") == "my-comic-v2.png")
    assert latest["status"] == "pending"
    # the returned version stays viewable in the decided history
    assert (uploads / first_name).exists()

    # approve the new one
    approved = leader_client.post(f"/leader/review/assessments/{latest['id']}",
                                  data={"action": "approve", "comment": "8格齊整"})
    assert approved.status_code == 200
    decided = store.get("assessment_records", latest["id"])
    assert decided["status"] == "completed" and decided["decided_by"] == leader_client.id
    assert decided["leader_comment"] == "8格齊整"

    # completed → no more filings
    final = scout_client.post("/assessments/child-protection/submit",
                              data=file_upload("third.png"))
    assert final.status_code == 409

    # and the task page wears the approved state with the artwork on show
    page = scout_client.get("/assessments/child-protection").get_data(as_text=True)
    assert "保護兒童章完成" in page and "my-comic-v2" not in page  # shown via URL, not name
    history = leader_client.get("/leader/review?status=decided").get_data(as_text=True)
    assert "已批准" in history


def test_wording_refresh_reaches_an_already_seeded_row(app, store, scout_client):
    """A row stored with the old copy (8 sentences) is brought up to date by
    the next seed pass, so deployed databases pick up wording changes."""
    from scout.assessments import catalog
    catalog(store)  # first boot seeds the row
    row = next(r for r in store.list("assessment_items")
               if r.get("id") == "child-protection-comic")
    stale = {**row,
             "description_zh": "細心閱讀33頁投影片，寫8句「情境＋自我保護」句子。",
             "criteria_json": [dict(c, zh="已寫好8句句子") if c.get("id") == "c2" else c
                               for c in row.get("criteria_json") or []]}
    store.update("assessment_items", row["id"], stale)

    catalog(store)  # second boot refreshes the stale wording

    fresh = store.get("assessment_items", row["id"])
    assert "6句" in fresh["description_zh"]
    c2 = next(c for c in fresh["criteria_json"] if c.get("id") == "c2")
    assert "6句" in c2["zh"]


def test_home_reaches_both_assessment_doors_in_one_tap(scout_client):
    """主頁一步直達考核：專科徽章與其他考核各有方塊，標明已批核數，
    另有考核總覽連去三個門的 hub；EN 版同樣齊全。"""
    import re
    home = scout_client.get("/home").get_data(as_text=True)
    assert 'href="/assessments/specialty' in home   # (…?sid=… rides along)
    assert 'href="/assessments/other' in home
    assert 'href="/assessments?' in home or 'href="/assessments"' in home  # 考核總覽 → hub
    assert "專科徽章" in home and "其他考核" in home
    assert "考核總覽" in home
    # both tiles carry an approved count, e.g. 0/3 已批核
    assert len(re.findall(r"\d+/\d+ 已批核", home)) >= 2

    scout_client.get("/set-language/en")
    english = scout_client.get("/home").get_data(as_text=True)
    assert "Proficiency badges" in english and "Other assessments" in english
    assert "All assessments" in english
    assert "專科徽章" not in english


def test_home_keeps_the_section_off_when_nothing_is_published(monkeypatch, scout_client):
    """未發佈任何考核時，主頁不擺兩個空方塊（內建目錄由種子碼補上，
    所以這裡直接令目錄回空，考核主頁本身仍然開得）。"""
    from scout.routes import scout_routes
    monkeypatch.setattr(scout_routes, "assessment_items_for_scout",
                        lambda st, user_id: [])
    home = scout_client.get("/home").get_data(as_text=True)
    assert 'href="/assessments/specialty' not in home
    assert "考核總覽" not in home
    # the nav door to the hub itself still works
    assert scout_client.get("/assessments").status_code == 200


def test_start_cta_lives_on_the_card_right_rail_and_never_inside_the_dropdown(
        app, store, scout_client):
    """▶ 開始任務 顯示在卡片右欄，無需展開 查看要求／提交考核 下拉框 —
    每一個帶任務頁的考核卡都要有常駐的右欄主按鈕。"""
    import re
    from scout.assessments import catalog
    catalog(store)

    page = scout_client.get("/assessments/other").get_data(as_text=True)
    assert 'class="assessment-item-head"' in page
    assert 'class="assessment-item-rail"' in page
    starts = [m.start() for m in re.finditer("▶ 開始任務", page)]
    assert starts, "the other-assessments list must offer a start door"
    for at in starts:
        # since the last <details> opened, the right rail must have appeared:
        # the CTA sits in the rail, never inside the dropdown body
        assert page.rfind('class="assessment-item-rail"', 0, at) > page.rfind("<details", 0, at)

    # the specialty list keeps the rail too (chip-only when there is no task page)
    specialty = scout_client.get("/assessments/specialty").get_data(as_text=True)
    assert 'class="assessment-item-rail"' in specialty

    css = (Path(__file__).resolve().parent.parent / "static/styles.css").read_text(
        encoding="utf-8")
    assert ".assessment-item-rail {" in css
    assert "@media (max-width: 560px)" in css.split(".assessment-item-rail {", 1)[1]
