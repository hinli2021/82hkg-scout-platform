"""The specialty badge track stays separate from progressive awards.

Leaders own the published catalogue and checklist; scouts file their completed
checklist and a leader records the decision. No points or ladder progress is
changed by this second track.
"""
from __future__ import annotations

from scout import engine
from scout.assessments import catalog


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
