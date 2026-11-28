**Mandatory browser prohibition:** Never use browser-opening tools, the VS Code integrated browser, Chrome, Chromium, Firefox, Playwright, browser MCP/automation, screenshots, or alternative browser-based verification. Do not retry a failed or hung browser operation and do not ask for permission. UI acceptance is manual by the user. Verify only with terminal commands, HTTP clients, source/template inspection, JavaScript syntax checks, tests, PostgreSQL, and Docker diagnostics.

# GitHub Copilot Project Instructions

1. Before code changes, read [docs/architecture.md](../docs/architecture.md), [docs/component-boundaries.md](../docs/component-boundaries.md), and all contracts relevant to the requested component.
2. Keep Core, Generator, Analyzer, RAG, and Evaluation responsibilities isolated.
3. Preserve the raw GPS table contract. Analyzer may derive fields only in its own output tables.
4. Do not change infrastructure or public contracts without updating this project's documentation and schemas.
5. Never give Analyzer or RAG database access to ground truth.
6. Use UTC storage, ISO 8601 API timestamps, UUID identifiers, meters, km/h, and explicit duration units.
7. Never commit credentials or actual private GPS histories.
8. Implement only the requested session scope; do not use session reports to claim unexecuted work.
9. Run and report focused tests. Never report unexecuted tests as successful.
10. Create a concise `docs/session-reports/session-NN.md` after implementation work.
11. Use one stable Docker Compose project identity: `rag-track-rag`.
12. Use configured host ports from `.env`; audit conflicts without automatically changing ports.
13. Before integration testing, check active jobs and safely recreate only the `rag-track-rag` project without deleting volumes or touching unrelated projects.
14. Verify container ownership and actual image IDs before removal.
15. Report terminal/HTTP/static verification separately from user-performed visual and accessibility acceptance.
16. Reuse `components/ui` design assets across Core and Generator.
