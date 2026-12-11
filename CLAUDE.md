# Project memory — Project 3 timetable app

## Purpose and workflow

Local Vietnamese web app for managing school data in SQLite and generating a lower-secondary school timetable. Reply in Vietnamese and preserve existing API field names where possible.

Run `run.bat` from the repository root. The stack uses Python 3.10+, FastAPI, SQLAlchemy, SQLite, OpenPyXL (for timetable export), and OR-Tools CP-SAT. Pages load in-memory bundled scripts via `/bundles/app.js`, `/bundles/admin.js`, and `/bundles/timetable.js` (generated on demand by `backend/app/js_bundle.py` from the ES modules in `frontend/`, with no Node/build step needed). Static assets, HTML pages, and bundles send `Cache-Control: no-cache` with ETag (`304`) revalidation, so no `?v=` query strings are needed.

| Page | Purpose |
| --- | --- |
| `/` | Saved-data counts, teacher stats, class–subject teacher matrix, and teacher daily distribution |
| `/admin` | Data editing, scheduling constraints, and objective settings |
| `/timetable` | Solve, view, inspect shared statistics, and export the timetable by week |
| `/docs` | API documentation |

## Data and persistence

- `main.py` registers pages, creates missing SQLite tables from `models.py` (all child tables including `lesson_block_rules` declare `ON DELETE CASCADE` foreign keys), and seeds the default weekly minimum setting at startup. `backend/data/timetable.db` is the primary data store. Routes use shared `read_session()` / `write_session()` helpers in `database.py` for consistent SQLite WAL snapshots and `BEGIN IMMEDIATE` write transactions.
- `routes/data.py` serves admin load, save, atomic save-all, clear, settings, and summary. `AUTO_ID` generates missing primary-key IDs on the backend for `classes` (`class_id`: `CLS-`), `subjects` (`subject_id`: `SUB-`), `teachers` (`teacher_id`: `TCH-`), `semester_config` (`semester_id`: `HK-`), and `school_holidays` (`holiday_id`: `NN-`). The admin save path writes the normalized result from validation, which skips completely blank rows. Validation errors identify the affected table and field.
- `db_io.py` derives `TABLES`, `TABLE_COLUMNS`, and `TABLE_PRIMARY_KEYS` directly from SQLAlchemy models in `models.py` (no column-name mapping layer) and writes changes in a single transaction; `input_validation.py` validates table data. `teacher_subjects` stores `(teacher_id, subject_id, excluded_class_ids)` where empty `excluded_class_ids` means all classes are enabled by default, and turning off a class adds its ID to `excluded_class_ids` (excluded from teaching). Class, teacher, and subject unavailability use `class_unavailable_slots`, `teacher_unavailable_slots`, and `subject_unavailable_slots` with the same time coordinates.
- Use `/api/timetable/admin-data` (`GET`, `PATCH`, `DELETE`) for all eleven grid/availability tables, `/api/timetable/admin-save-all` (`POST`) for atomic multi-section saves, `/api/timetable/constraints/teaching-load` and `/api/timetable/constraints/lesson-blocks` for specialized constraints, and `/api/timetable/objective` for optimization preferences.
- Keep availability tables in the same in-memory grid state as input data. Unsaved admin drafts (tables, availability, teaching limits, lesson blocks, and objective) are unified in `sessionStorage` with saved-snapshot base checks so reloads preserve valid drafts while explicit DB reload/clear discards them.

## Admin behavior

- Keep the current section, table, selection context, and both page and grid scroll positions when a user clicks **Xác nhận**, **✓**, or applies a bulk change. Update the affected rows in place or restore scroll after rendering. Close the editor when appropriate and show feedback beside the work area. Use `focus({ preventScroll: true })` when restoring focus.
- `admin.js` keeps table drafts and their last saved values (persisted in `sessionStorage` across page reloads and cleared on save or explicit DB reload). **Kiểm tra và lưu** submits the active table. **Lưu tất cả thay đổi** submits all changed tables, teaching limits, lesson blocks, and objective atomically in one transaction via `/api/timetable/admin-save-all`. Row and subject removal require two clicks.
- `frontend/admin/teacher-subjects.js` renders `teacher_subjects` as a split view: the left table manages subjects each teacher can teach (multiple subjects per teacher), and clicking a subject displays `Tên giáo viên (Mã giáo viên) - Môn` on the right with checkboxes of classes from `classes`. By default all classes are enabled (`excluded_class_ids = []`); unchecking classes adds them to `excluded_class_ids` so that teacher–subject pair cannot teach those classes. Deleting a class prunes its ID from `teacher_subjects.excluded_class_ids`.
- `frontend/admin/demand-matrix.js` uses the same subject order as the Subjects table.
- `frontend/admin/table-grid.js` displays semester and holiday dates as `dd/mm/yy`, with a native date picker.
- `busy-editor.js` renders all three availability editors (`teacher_unavailable_slots`, `class_unavailable_slots`, `subject_unavailable_slots`) using the shared `weekly-timeline.js` and `busy-impact.js` (live capacity summary, bottleneck warnings, and indirect-block indicators across the three tables).
- `frontend/admin/lesson-blocks.js` manages consecutive lesson block rules per class–subject.

## Solver semantics

- `routes/timetable.py` reads the database and calls `solver.py`. CP-SAT solves one sample week, enforcing teaching limits, teacher qualifications (including per-subject eligible classes `qualified_classes`), lesson blocks, and teacher/class availability.
- `objective_mode` in `AppSetting` stores the two states of **Hàm mục tiêu**: mode 0 finds a feasible schedule and mode 1 minimizes per-session interleaved teacher gaps (`tiết trống xen kẽ`, excluding `teacher_unavailable_slots` and never counting across morning/afternoon sessions). Always use the Vietnamese term `tiết trống xen kẽ` consistently across UI, diagnostics, docs, and tests. Retain the first feasible schedule if optimization times out without a solution.
- `calendar_expand.py` repeats the sample week across the semester and omits lessons on fixed holidays.
- Run `python -m unittest discover -s tests` from `backend` with the project virtual environment active.

## Weekly results, shared statistics, and export

- `/api/solve` supports inline and background subprocess execution (`run_id`), event-driven SSE notifications (`/api/solve/{run_id}/events`), active-run reconnect (`/api/solve/active`), and cancellation (`DELETE /api/solve/{run_id}`). `/timetable` caches per-week lessons and lazily renders the collapsible full weekly lesson list only when expanded.
- `/api/timetable/saved` stores and reloads the single saved SQLite snapshot; `/api/timetable/stats` serves shared sample-week statistics computed by `timetable_stats.py` (including `day_totals` per weekday).
- `frontend/teacher-subject-loads.js` renders the shared stats tables on both `/` and `/timetable`: the teacher stats table labels gaps as `Tiết trống xen kẽ` with a `<tfoot>` totals row (weekly periods + total interleaved gaps), and the teacher daily distribution table includes a `<tfoot>` row summarizing per-day taught periods (`day_totals`) and `Buổi 1 tiết` while leaving row-only columns (`Ngày dạy`, `Buổi dạy`, `Tiết/ngày`) as `—`.
- `POST /api/timetable/export` uses `timetable_export.py` to export one displayed weekly grid (class or teacher) to XLSX.
