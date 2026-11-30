# Project memory — Project 3 timetable app

## Purpose and workflow

Project 3 is complete. This file records the delivered app's behavior for maintenance.

Local Vietnamese web app for importing school data, editing it, and generating a lower-secondary school timetable. Treat the sample workbook as synthetic demonstration data. Reply in Vietnamese and preserve existing workbook and API field names where possible.

Run `backend\run.bat` from the repository root. The stack uses Python 3.10+, FastAPI, SQLAlchemy, SQLite, OpenPyXL, and OR-Tools CP-SAT. The runtime serves the checked-in admin bundle. Rebuild it with `node backend/build_admin.cjs` after changing an admin source module, and update the bundle URL version in `admin.html` when shipping the change.

| Page | Purpose |
| --- | --- |
| `/` | Excel import, saved-data counts, weekly teacher loads, and subject assignments |
| `/admin` | Data editing, scheduling constraints, and objective settings |
| `/timetable` | Solve and view the timetable by week |
| `/docs` | API documentation |

## Data and persistence

- `main.py` registers pages and creates missing SQLite tables at startup. `backend/data/timetable.db` is runtime data and is Git-ignored. A fresh database returns empty rows and column metadata from the admin table APIs.
- `routes/data.py` serves admin load, save, clear, settings, and summary. The admin save path writes the normalized result from validation, which skips completely blank rows. Validation errors identify the affected table and field.
- `input_schema.py`, `excel_import.py`, and `input_validation.py` define and validate workbook data. Headers are on row 4 and data starts on row 5.
- `db_io.py` maps sheets to SQLAlchemy models and replaces input tables in a single transaction. Class blocks are stored in `class_unavailable_slots`, keyed by class, weekday, session, and period number. Teacher blocks use `GV_Ban` and the same time coordinates.
- `INPUT_SHEETS` defines the eight workbook tables. Legacy `PhanCong`, `GV_Ban` and `Lop_Ban` sheets are ignored by Excel imports. Existing reference assignments are cleared on import; solver output comes from `/api/solve`.
- Use `/api/timetable/input-data` for the eight input tables, `/api/timetable/constraints/*` for application-managed rules, and `/api/timetable/objective` for optimization preferences. Mixed grid saves use `PATCH /api/timetable/admin-data` for atomic writes.
- Excel preview and apply use the same incremental SQLite write, with a rollback for preview. Keep stable IDs to preserve valid constraints. Apply rechecks the preview baseline and the exact set of pruned references.
- Keep availability tables in the same in-memory grid state as input data. Fetch them at initial load or explicit reload, keep drafts across tab switches, and refresh only affected rule caches after successful saves.
- The checked-in sample XLSX contains synthetic data for demonstrations. On a fresh database, clear the default weekly minimum of 19 periods and save the teaching-load setting before solving the sample. At 19, the sample reports a weekly minimum conflict.

## Admin behavior

- Keep the current section, table, selection context, and both page and grid scroll positions when a user clicks **Xác nhận**, **✓**, or applies a bulk change. Update the affected rows in place or restore scroll after rendering. Close the editor when appropriate and show feedback beside the work area. Use `focus({ preventScroll: true })` when restoring focus. Confirmations update the draft when **Kiểm tra và lưu** is the database write boundary.

- `admin.js` keeps table drafts and their last saved values. **Kiểm tra và lưu** submits the active table. **Lưu tất cả thay đổi** submits the changed input tables, including the two availability tables, in one PATCH. The backend validates them with the saved data and returns the affected tables for merging into the drafts. Specialized rule and settings editors have their own save actions. Reload discards unsaved edits. Row and subject removal require two clicks. The same button width is used for both labels, and a pending selection is highlighted. Clearing the current table edits the draft. The separate all-data action is in a collapsed section.
- `static/admin/demand-matrix.js` uses the same subject order as the Subjects table. The grid supports selecting a range or class row, copying and pasting with the clipboard, and copying a class row to the rest of its grade after a second confirmation.
- `static/admin/table-grid.js` displays semester and holiday dates as `dd/mm/yy`, with a native date picker. The two IDs are hidden and generated when saving new rows. API dates use ISO format.
- The time-slot editor supports moving blocks, editing them, and copying activities across a range of weekdays. Time slots can represent either lessons or activities such as **Truy bài**.
- `teacher-busy.js` and `class-busy.js` render separate availability editors using the shared `weekly-timeline.js`. Each has a dropdown and per-day controls for **Sáng**, **Chiều**, and the whole day. Morning precedes afternoon. Pressed session controls are red. Clicking a lesson toggles its block and shows a red X. Activity blocks display as context. The class editor has no separate group dropdown.
- The former `/busy` page and its dedicated API routes were retired. Availability is edited at `/admin`.
- Keep save and delete confirmations selectable. Dismiss them on functional clicks and selector changes. Background clicks, text selection, and clipboard shortcuts leave the confirmation visible.

## Solver semantics

- `routes/lesson_options.py` exposes `GET /api/timetable/constraints/lesson-options` for weekly slot metadata and eligible assignments and `PUT /api/timetable/constraints/lesson-options/batch` for atomic scope updates. The batch request carries the original rows to detect concurrent changes. Copy and bulk apply use `preview=true` before changing the draft.
- Each option targets a weekday teaching slot and an exact class, subject, and teacher tuple. The solver applies every relevant allow list and excludes matching forbids. These checks apply to single periods and each period of a consecutive block. Availability, teacher qualifications, and positive lesson demand also constrain eligible assignments.
- The former fixed-lesson editor and route were removed. The current timetable endpoint reads `lesson_options`. The solver and diagnostics still accept legacy fixed lessons in direct calls covered by tests. Existing SQLite files may retain the unused `fixed_lessons` table because startup only creates missing tables.

`routes/timetable.py` reads the database and calls `solver.py`. CP-SAT solves one sample week. It enforces the configured teaching limits, qualifications, and availability, and prevents class and teacher clashes.

- `objective_mode` in `AppSetting` stores the three states of **Hàm mục tiêu**. Mode 0 (the default in the app) finds a feasible schedule, mode 1 minimizes teacher gaps, and mode 2 also balances each teacher's subject mix. A gap is an available teaching slot between two taught slots on the same weekday and session.
- Mode 2 sums absolute deviations `|k * subject_periods - teacher_periods|` over each teacher's `k` subjects with assignment candidates. A gap gets a weight greater than the upper bound of the entire balance penalty, so balance can improve only at equal gap count. Retain the first feasible schedule if optimization times out without a solution.
- Model building, the initial feasibility search, and optional optimization share one time limit. If the initial CP-SAT search returns `UNKNOWN`, the API reports `timeout`. Once a feasible schedule exists, an optimization timeout can still return a feasible schedule.

`calendar_expand.py` repeats the sample week across the semester and omits lessons on fixed holidays. Holiday weeks may therefore have fewer lessons. Make-up scheduling and date-specific availability remain future work.

## Lesson option and block editor handoff

- `static/admin/lesson-options.js` renders the three scopes. It maintains pane edits, pending slot changes, and confirmed draft rows. Confirm a changed pane before confirming its slot, then save the scope. Clicking a selected slot again discards that slot's pending edits. Clicking save with an unchanged draft is allowed when no slot confirmation is pending.
- Use `dataSet.Mon` for subject order and numeric comparison of teacher IDs for teacher order. Teacher selectors and copy dialogs render the display name followed by the ID in parentheses.
- The option editor combines saved availability from the API with blocks currently marked in `Lop_Ban` and `GV_Ban`. An unsaved block takes effect immediately in the editor, and removing a saved block takes effect after the availability grid is saved. Busy owner cells cannot be selected. The picker excludes unavailable combinations in both panes. Existing rows visible in an open editor can be marked unavailable and removed manually.
- `static/admin/lesson-blocks.js` puts its three view switches on a separate row. The current class or subject clear action sits beside the copy action. The global clear action stays in the main admin toolbar.
- Run `python -m unittest discover -s tests` from `backend` with the project virtual environment active. `test_lesson_options.py` covers cross-scope conflicts, batch preview and persistence, and availability filtering. For UI verification, block a class period, switch to the option tables before saving, check the blocked cell and picker, then verify that a second click on a selected unblocked slot cancels its pending edit.

## Weekly results and export

- `/api/solve` includes class, teacher, and slot IDs on each lesson. It returns the class roster and teaching slots alongside the existing teacher loads. The result page filters a selected week by class or teacher ID, including entities with zero lessons.
- `POST /api/solve` defaults to 30 seconds. With a UUID `run_id`, it starts a subprocess and returns HTTP 202 with a status URL. Retrying the same ID and time limit reuses the run. `GET /api/solve/{run_id}` returns 202 while running and the result when complete. `DELETE /api/solve/{run_id}` requests cancellation. The result includes `solve_seconds` when the solver ran.
- `GET /api/solve/{run_id}/events` sends SSE heartbeats every 10 seconds and a completion event when the result is ready. A reconnect after completion receives the same completion event. The browser fetches the result from the status URL and polls every 10 seconds if SSE is unavailable.
- Runs and their completed results are held in one server process. Results remain available for 15 minutes after completion. A 32-character hexadecimal UUID is accepted. Requests without a run ID still return the result directly. Malformed query parameters, including a time limit outside 1–3600 seconds, return HTTP 422.
- A missing saved semester returns HTTP 200 with `status: "error"` and diagnostic `MISSING_SEMESTER` in both inline and subprocess modes. This uses the existing result panel and occurs before solver timing begins. Save the semester in admin or import `HocKy` before retrying.
- `static/timetable.js` builds the weekly grid from configured teaching slots and solved lessons. It shows morning before afternoon and marks holidays in the column headings. Sample-week teacher loads and subject assignments follow the grid. The expandable full weekly list comes last.
- `static/teacher-subject-loads.js` renders the same per-teacher subject breakdown on both pages. The timetable page uses the result currently displayed, including a fresh unsaved solve. The homepage uses the saved result.
- Teacher loads carry `subject_periods` from the sample week before holiday expansion. For older SQLite snapshots, `helpers.teacher_subject_periods` recovers available counts by deduplicating expanded lessons by teacher and weekly slot. The shared renderer flags incomplete breakdowns.
- `/api/timetable/saved` uses HEAD for availability (200 with a snapshot, 204 when empty), GET to reload, and PUT to replace the single saved SQLite snapshot. The homepage reads the saved sample-week teacher loads. An explicit all-data clear also deletes the saved timetable.
- Store the active admin section and the last table separately in session storage. A page reload in the same tab restores **Hàm mục tiêu** if it was open. Keep the last table available when the user switches back. Reloading the objective settings from the database keeps the objective panel open.
- `POST /api/timetable/export` uses `timetable_export.py` to write the displayed grid to an XLSX with OpenPyXL. The export covers one week and one class or teacher per download.
