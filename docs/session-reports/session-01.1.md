# Session 01.1 — UI Design and HTMX Refresh Stabilization

## Summary

Implemented the shared Core design system, dashboard pagination, test details and test-specific jobs UI. Fixed the confirmed stale test-table defect in the HTMX create/delete paths.

## Root cause and fix

The previous create and delete UI handlers returned `partial.html` to `#ui-message`. That fragment only displayed a notification; it neither rendered nor targeted the test table, and no HTMX event listener refreshed it. As a result, the database changed while the page retained stale rows and counters.

Create and delete now render authoritative database-backed fragments and use `hx-swap-oob` for the notification, test table, and dashboard count. The initiating request targets a hidden operation sink with `hx-swap="none"` so OOB fragments update independent elements without replacing the form. Creation always returns page 1 with the selected page size. Deletion retains the requested page when possible and clamps to the nearest last page if that page became empty. Failure responses return only an error notification and preserve the table and creation form. HTMX is configured to swap 4xx HTML errors. Deleting from details returns `HX-Redirect` to the updated list with a success notification.

## Implemented UI

- Shared base layout with future components visibly disabled.
- Local CSS token system, responsive layout, local HTMX asset, accessible confirmation dialog, and shared status styles.
- Database-backed dashboard summary, test table, count, page size, and pagination.
- Test details, dataset counts, technical metadata, copy controls, test-only active jobs/history, and targeted 10-second job panel refresh.
- Status filters and paginated job history.

## Modified and added files

- `components/core/app/main.py`
- `components/core/app/services.py`
- `components/core/app/static/app.js`
- `components/core/app/static/design-system.css`
- `components/core/app/static/htmx.min.js`
- `components/core/app/static/htmx.LICENSE`
- `components/core/app/templates/base.html`
- `components/core/app/templates/dashboard.html`
- `components/core/app/templates/macros.html`
- `components/core/app/templates/test-details.html`
- `components/core/app/templates/fragments/*`
- `components/core/tests/test_ui_refresh.py`
- `docs/ui-design-system.md`
- `docs/session-reports/session-01.1.md`
- `README.md`

## Verification

- Python source compilation and Jinja template loading passed.
- JavaScript syntax check (`node --check`) passed.
- `docker compose config` passed.
- Rebuilt only the changed `core` image; PostgreSQL and its persistent volume were retained.
- Core restarted on `127.0.0.1:18080`; `/health/ready`, dashboard, paginated table fragment, local HTMX asset, and local CSS each returned HTTP 200.
- Unit, PostgreSQL integration, and HTMX response integration suites: **13 passed** (5 unit, 3 PostgreSQL integration, 5 UI/HTMX integration).
- Additional requests against the running service verified create OOB table/count refresh, page-2 fragment response, delete OOB refresh, test details navigation, details deletion `HX-Redirect`, deletion rejection with an active lock, and cleanup of resources created during those requests.
- The last-record deletion test verified the response renders the preceding page, updated database count, and selected page size.
- Existing test environments and persistent database data were preserved.
- No embedded browser was used, per the explicit instruction. Server-side/HTTP response behavior is verified; browser visual layout and actual HTMX DOM swapping remain manual checks below.

The test run emitted only dependency/template deprecation warnings from Starlette; no test failures occurred.

## Manual checks still required

- Open `http://127.0.0.1:18080` in a browser and verify responsive layout at 1920, 1440, 1024, 768, and 390px.
- Confirm the in-page delete confirmation dialog is keyboard accessible and no browser alert is shown.
- Capture and visually inspect `docs/screenshots/core-dashboard.png` and `docs/screenshots/core-test-details.png`.
- Confirm HTMX OOB updates appear without a browser reload.
