# Core UI Design System

## Design tokens

The shared tokens live in [`components/ui/design-system.css`](../components/ui/design-system.css) under `:root`; service images copy this shared source into their static directories. The palette uses navy `#172B49`, primary blue `#2563EB`, application background `#F3F5F9`, white surfaces, slate secondary text, light borders, and semantic green/amber/red status colors. Spacing increments use 8px multiples; cards use a 10px radius and a subtle shadow. Typography uses the system sans-serif stack without remote fonts.

## Shared layout and assets

- `templates/base.html` provides branding, component navigation, notifications, content container, dialog, and local script/style loading.
- `templates/macros.html` provides status and button macros.
- `templates/fragments/` contains reusable notification, table, operation, and job panels.
- `static/design-system.css` is the shared responsive token and component stylesheet.
- `static/app.js` handles confirmation, clipboard support, formatting, and HTMX 4xx fragment swaps.
- HTMX is vendored at `static/htmx.min.js`; the UI has no CDN/runtime network dependency.

New components should extend `base.html`, use the existing tokens and shared macros, and add component-specific fragments rather than copying the global styles. Navigation keeps only unimplemented components disabled.

## HTMX updates

The test list and its total-count card are rendered from database queries. Create and delete requests return `hx-swap-oob` fragments for the notification, paginated test table, and dashboard count; the main request uses `hx-swap="none"` so the fragments are applied without replacing unrelated page content. Create always renders page 1 using the currently selected page size. Delete uses the current page and page size, then clamps the page to the last available database page. Deletion from test details uses `HX-Redirect` to the updated dashboard and a one-time query-string notification.

The test job panel refreshes every 10 seconds via a targeted HTMX request and does not reload the whole page. Client-side confirmation uses an accessible in-page dialog. HTMX 4xx responses are allowed to swap their error notification while preserving the database-backed table.

## Responsive behavior and accessibility

The layout supports narrow mobile screens through grid changes, horizontally scrolling tables, and stacked forms. Focus indicators, semantic headings/tables, form labels, ARIA notification/status labels, and textual status values supplement color. Technical identifiers wrap inside their metadata cells.

## Session 04.1 shared asset organization

`components/ui/design-system.css` and `components/ui/htmx.min.js` are the build-time
shared sources for Core and Generator Docker images. Component-specific JavaScript remains
in each component. Shared asset URLs include `?v=20261125`; Session 04.2
Generator CSS and JavaScript use `?v=20261126-044` so browsers do not reuse the
previous form and styling assets.

Browser navigation URLs come from `CORE_PUBLIC_URL`, `GENERATOR_PUBLIC_URL`,
and `ANALYZER_PUBLIC_URL`; internal Docker addresses such as `core:8080`,
`analyzer:8082`, and `routing:8002` are used only for service-to-service
communication and are never rendered as browser links.

Analyzer reuses `components/ui/design-system.css` and the vendored
`components/ui/htmx.min.js` in its Jinja2 layout. It adds only
`components/analyzer/app/static/analyzer.css` for Analyzer-specific responsive
tables, metadata, and document inspection. Core and Generator expose the
configured Analyzer public URL; test details preserve the selected test ID.

RAG reuses the shared design-system CSS and preserves the same component
navigation and test context. Embedding ingestion and retrieval inspection use
server-rendered forms. The Assistant uses a small local script for example
questions, dataset selection, and in-page answer submission. Without JavaScript,
the form still returns a server-rendered HTML page.

## Session 08 Assistant workflow

Select a dataset, enter a question, and choose **Ask Assistant**. When exactly
one current published collection and fully compatible ready index exist, the
pair is selected automatically. Multiple options are shown in Advanced
settings; stale or incompatible options are excluded and the backend rechecks
freshness at execution time. No provider request is made by selecting a
dataset. Embedding and language-model settings are server-controlled; filters
and Top-K are optional.

The answer shows citations, limitations and recent history. **How this answer
was generated** displays the actual execution path, retrieved documents, scores,
and evidence supplied to the model when available. Structured calculations and
empty-evidence paths explicitly show that the model or vector search was not
used. Historical answers created before this change may lack the newer detailed
diagnostics. Collapsed terminology help explains the pipeline without changing
the published documents or API enum values.

English controls do not imply that English dates and document types are
automatically interpreted as structured filters: the existing deterministic
query interpreter is primarily Russian-oriented. Use the Advanced settings
filters when an exact driver, date or document type is required.

The default processing choice is semantic search. The opt-in deterministic
choice retains natural-language interpretation and supported calculations.
Driver, date, document type, and reliability filters start empty; helper text
explains that an empty selection means all drivers or document types, any
date, and any reliability. Error details are collapsed and retain Unicode.

The Assistant sends its form without navigating away, preserves the entered
settings, displays a loading state, and disables duplicate submission. Empty
date inputs mean no date restriction; invalid or reversed dates are reported
in the page. A client timeout warns that server work may still complete and
suggests checking history before retrying. Markdown answers render with raw
HTML disabled and unsafe link protocols rejected; source references open
expandable evidence. Visual and accessibility acceptance remains manual.

## Active-dataset GPS Tracks

Core test details expose Overview, GPS Tracks, Generation runs, and Jobs
navigation. GPS Tracks reads the active source dataset, not an individual
historical job. Driver controls show the synthetic display name and UUID,
support multi-selection and an explicit Select all action, and cap each request
at 20 drivers. Driver colors are deterministically assigned from IDs. The view
shows actual observation counts separately from the bounded display-point
count; requests are downsampled deterministically to at most 1,000 points per
driver by default and 2,000 at the API boundary.

The entire historical dataset is the default time filter. Date selection uses
the chosen date in the viewer's local timezone; custom timestamps are converted
to timezone-aware ISO timestamps before requesting Core. The map uses local SVG
rendering and contains no external map tiles, so displaying tracks does not
require external tile connectivity. Polyline segments break across gaps longer
than five minutes; such observed gaps are not assertions of hardware failure.
The map uses no ground-truth data.

HTTP responses, rendered HTML, JavaScript syntax, static assets, and API
integration tests are the available automated checks. They do not replace the
user's manual visual and browser-accessibility acceptance.
