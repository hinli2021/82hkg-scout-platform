# 📁 Workspace — 82hkg-scout-platform

**Branch:** `arena/b23d6fd5-82hkg-scout-platform` · **HEAD:** `42d4d7a` (pushed ✅) · **Status:** clean
**Project:** 童軍進度平台 — Scout Progress Platform (Flask + Jinja, Python edition)

---

## 🚀 Start here
| What | Where |
|---|---|
| Project docs | `README.md` · `LAUNCH.md` · `DEMO.md` |
| App entry | `app.py` |
| Run locally | `python3 app.py` (deps in `/tmp/venv-scout`) |
| Tests | `/tmp/venv-scout/bin/python -m pytest tests/ -q` — **592 passed, 11 skipped** |
| Assessment feature docs | `docs/08-assessment-track.md` |
| DB migration (run manually in Supabase SQL Editor) | `tools/migrations/20261013_specialty_assessments.sql` |

## ✨ Recent commits
1. **`42d4d7a`** — 獎章 topbar button opens a 3-door redirect page first
   (topbar `🧭 考核` → `🎖 獎章`; hub cards: 進度性獎章 → `/badges`, 專科徽章, 其他考核; badges page retitled 進度性獎章)
2. **`39e7663`** — assessment feature (17 files):
   - **New:** `scout/assessments.py`, `templates/scout/assessment_hub.html`, `templates/scout/assessment_list.html`,
     `tests/test_assessments.py`, `docs/08-assessment-track.md`, `tools/migrations/20261013_specialty_assessments.sql`
   - **Updated:** `scout/routes/scout_routes.py`, `scout/routes/leader_routes.py`, `scout/schema.py`,
     `static/styles.css`, `templates/base.html`, `templates/leader/content.html`, `templates/leader/review.html`,
     `templates/scout/badges.html`, `tests/test_pages.py`, `tests/test_scout_flow.py`, `tools/supabase_schema.sql`

## 🗂 Folder guide
- `scout/` — core package: routes (blueprints), storage drivers (local/Sheets/Supabase), engine, schema
- `templates/` — Jinja: `scout/` `leader/` `auth/` `partials/`
- `static/` — `styles.css`, `js/` (scout, leader, drill, cave, gacha…), `img/` (quest & badge artwork)
- `tests/` — 38 pytest suites · `tools/` — offline demo, release packer, checks, migrations
- `docs/` — guides 01–08 · `data/db/` — local JSON runtime data (never pushed) · `content/` — quiz banks

---

## 🌳 Full tree
```
├── api/
│   └── index.py  (3 KB)
├── content/
│   └── member-badge/
│       ├── MembershipBadge.pdf  (643 KB)
│       ├── README-item4-quiz.md  (3 KB)
│       ├── cave.json  (33 KB)
│       ├── ceremony-bank.json  (36 KB)
│       ├── drill.json  (86 KB)
│       ├── guide.json  (25 KB)
│       ├── item4-answer-key.json  (12 KB)
│       ├── item4-question-bank.json  (17 KB)
│       ├── reference-quiz-engine.js  (9 KB)
│       ├── reference-quiz-test.js  (2 KB)
│       └── river.json  (20 KB)
├── data/
│   ├── db/
│   │   ├── announcements.json  (2 B)
│   │   ├── audit_log.json  (129 KB)
│   │   ├── badge_awards.json  (2 B)
│   │   ├── badges.json  (26 KB)
│   │   ├── password_reset_requests.json  (2 B)
│   │   ├── password_resets.json  (2 B)
│   │   ├── points_ledger.json  (5 KB)
│   │   ├── progress_records.json  (7 KB)
│   │   ├── redemptions.json  (2 B)
│   │   ├── rewards.json  (1 KB)
│   │   ├── sessions.json  (2 B)
│   │   ├── settings.json  (1 KB)
│   │   ├── stats.json  (1 KB)
│   │   ├── suggestions.json  (3 KB)
│   │   ├── tasks.json  (49 KB)
│   │   └── users.json  (5 KB)
│   └── uploads/  ⤷ 1 image/asset files (collapsed)
├── docs/
│   ├── screens/
│   │   ├── README.md  (542 B)
│   │   └── vercel-env-howto.svg  (7 KB)
│   ├── 01-architecture.md  (14 KB)
│   ├── 02-google-sheets-setup.md  (7 KB)
│   ├── 03-email-setup.md  (3 KB)
│   ├── 04-github.md  (4 KB)
│   ├── 05-vercel.md  (8 KB)
│   ├── 06-safe-updates.md  (19 KB)
│   ├── 07-supabase-trial.md  (2 KB)
│   ├── 08-assessment-track.md  (2 KB)
│   └── README-daily.md  (2 KB)
├── scout/
│   ├── drivers/
│   │   ├── local.py  (7 KB)
│   │   ├── sheets.py  (16 KB)
│   │   └── supabase.py  (8 KB)
│   ├── routes/
│   │   ├── __init__.py  (68 B)
│   │   ├── auth_routes.py  (29 KB)
│   │   ├── daily_routes.py  (7 KB)
│   │   ├── feedback_routes.py  (7 KB)
│   │   ├── gacha_routes.py  (5 KB)
│   │   ├── helpers.py  (4 KB)
│   │   ├── leader_routes.py  (116 KB)
│   │   ├── profile_routes.py  (36 KB)
│   │   └── scout_routes.py  (89 KB)
│   ├── assessments.py  (8 KB)
│   ├── auth.py  (11 KB)
│   ├── content.py  (11 KB)
│   ├── daily.py  (15 KB)
│   ├── engine.py  (47 KB)
│   ├── gacha.py  (25 KB)
│   ├── mailer.py  (6 KB)
│   ├── mascots.py  (2 KB)
│   ├── patrol_game.py  (15 KB)
│   ├── schema.py  (32 KB)
│   ├── store.py  (60 KB)
│   └── util.py  (3 KB)
├── static/
│   ├── img/  ⤷ 235 image/asset files (collapsed)
│   ├── js/
│   │   ├── bridge.js  (40 KB)
│   │   ├── cave.js  (37 KB)
│   │   ├── daily.js  (27 KB)
│   │   ├── drill.js  (91 KB)
│   │   ├── effects.js  (24 KB)
│   │   ├── flag.js  (44 KB)
│   │   ├── gacha.js  (6 KB)
│   │   ├── leader.js  (6 KB)
│   │   ├── login.js  (4 KB)
│   │   ├── patrol.js  (35 KB)
│   │   └── scout.js  (18 KB)
│   ├── gacha.css  (19 KB)
│   └── styles.css  (267 KB)
├── templates/
│   ├── auth/
│   │   ├── forgot.html  (2 KB)
│   │   ├── forgot_done.html  (654 B)
│   │   ├── forgot_reset.html  (5 KB)
│   │   ├── forgot_sent.html  (2 KB)
│   │   ├── leader_login.html  (4 KB)
│   │   ├── login.html  (5 KB)
│   │   ├── reset_invalid.html  (1 KB)
│   │   ├── reset_password.html  (1 KB)
│   │   ├── scout_names.html  (2 KB)
│   │   ├── scout_password.html  (2 KB)
│   │   ├── setup.html  (3 KB)
│   │   └── welcome.html  (4 KB)
│   ├── leader/
│   │   ├── accounts.html  (15 KB)
│   │   ├── announcements.html  (3 KB)
│   │   ├── audit.html  (1 KB)
│   │   ├── cave_questions.html  (6 KB)
│   │   ├── cave_walls.html  (6 KB)
│   │   ├── content.html  (33 KB)
│   │   ├── feedback.html  (4 KB)
│   │   ├── overview.html  (7 KB)
│   │   ├── review.html  (13 KB)
│   │   ├── rewards.html  (5 KB)
│   │   ├── settings.html  (17 KB)
│   │   └── task_editor.html  (7 KB)
│   ├── partials/
│   │   └── macros.html  (14 KB)
│   ├── scout/
│   │   ├── _gacha_reveal.html  (2 KB)
│   │   ├── _map_art.html  (1 KB)
│   │   ├── assessment_hub.html  (2 KB)
│   │   ├── assessment_list.html  (4 KB)
│   │   ├── badge_detail.html  (11 KB)
│   │   ├── badge_intro.html  (27 KB)
│   │   ├── badges.html  (4 KB)
│   │   ├── bridge.html  (5 KB)
│   │   ├── cave.html  (4 KB)
│   │   ├── daily.html  (3 KB)
│   │   ├── drill.html  (5 KB)
│   │   ├── feedback.html  (3 KB)
│   │   ├── flag.html  (7 KB)
│   │   ├── gacha.html  (10 KB)
│   │   ├── home.html  (10 KB)
│   │   ├── leaderboard.html  (9 KB)
│   │   ├── patrol.html  (15 KB)
│   │   ├── profile.html  (21 KB)
│   │   ├── rewards.html  (3 KB)
│   │   └── task.html  (17 KB)
│   ├── base.html  (9 KB)
│   └── health.html  (4 KB)
├── tests/
│   ├── conftest.py  (5 KB)
│   ├── test_assessments.py  (8 KB)
│   ├── test_auth.py  (45 KB)
│   ├── test_backup_tool.py  (5 KB)
│   ├── test_bridge_assess.py  (17 KB)
│   ├── test_catalogue_boot.py  (10 KB)
│   ├── test_cave_game.py  (23 KB)
│   ├── test_daily_challenge.py  (9 KB)
│   ├── test_deployment_dependencies.py  (3 KB)
│   ├── test_drill_assess.py  (8 KB)
│   ├── test_engine.py  (17 KB)
│   ├── test_feedback.py  (5 KB)
│   ├── test_flag_game.py  (18 KB)
│   ├── test_gacha.py  (9 KB)
│   ├── test_game_copy_refresh.py  (1 KB)
│   ├── test_leader.py  (45 KB)
│   ├── test_leader_cave_editor.py  (11 KB)
│   ├── test_leader_cave_walls.py  (7 KB)
│   ├── test_member_badge_guide.py  (33 KB)
│   ├── test_migrate_member_five_games.py  (11 KB)
│   ├── test_pages.py  (41 KB)
│   ├── test_parity.py  (5 KB)
│   ├── test_patrol_game.py  (39 KB)
│   ├── test_profile.py  (36 KB)
│   ├── test_redeploy_keeps_data.py  (7 KB)
│   ├── test_repair_games.py  (14 KB)
│   ├── test_scout_flow.py  (42 KB)
│   ├── test_service_account_tooling.py  (2 KB)
│   ├── test_setup_check.py  (6 KB)
│   ├── test_sheets_driver.py  (23 KB)
│   ├── test_sound_music.py  (2 KB)
│   ├── test_storage_fallback.py  (9 KB)
│   ├── test_supabase_driver.py  (7 KB)
│   └── test_topbar_nav.py  (1 KB)
├── tools/
│   ├── checks/
│   │   ├── check_bridge.py  (20 KB)
│   │   ├── check_bridge_row.py  (5 KB)
│   │   ├── check_cave.py  (17 KB)
│   │   ├── check_cave_editor.py  (4 KB)
│   │   ├── check_daily.py  (5 KB)
│   │   ├── check_doors.py  (6 KB)
│   │   ├── check_drill.py  (46 KB)
│   │   ├── check_exit.py  (11 KB)
│   │   ├── check_names.py  (10 KB)
│   │   ├── check_offline.py  (43 KB)
│   │   ├── check_reset.py  (11 KB)
│   │   ├── check_written.py  (3 KB)
│   │   ├── demo_reset.py  (4 KB)
│   │   └── shots.py  (4 KB)
│   ├── migrations/
│   │   └── 20261013_specialty_assessments.sql  (923 B)
│   ├── backup_sheet.py  (9 KB)
│   ├── bootstrap_browser.sh  (1 KB)
│   ├── bridge_preview.py  (4 KB)
│   ├── check-service-account.html  (10 KB)
│   ├── check_sheets.py  (6 KB)
│   ├── copy_to_supabase.py  (3 KB)
│   ├── make_mascot_tiles.py  (2 KB)
│   ├── migrate_member_five_games.py  (18 KB)
│   ├── offline_demo.py  (43 KB)
│   ├── optimise_screens.py  (1 KB)
│   ├── pack_release.py  (3 KB)
│   ├── push.sh  (1 KB)
│   └── supabase_schema.sql  (6 KB)
├── .env.example  (1 KB)
├── .gitignore  (1 KB)
├── .vercelignore  (274 B)
├── DEMO.md  (10 KB)
├── LAUNCH.md  (11 KB)
├── README.md  (31 KB)
├── app.py  (18 KB)
├── requirements.txt  (243 B)
└── vercel.json  (623 B)
```
*`static/img/quest/**` asset folders collapsed — 200+ artwork files.*
