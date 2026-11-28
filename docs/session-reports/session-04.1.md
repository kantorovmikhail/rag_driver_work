# Session 04.1 — Docker Environment & Web Navigation Stabilization

## Summary

This session audited Docker Compose ownership and host ports, removed one obsolete
project-owned Core one-off container, standardized public ports, corrected cross-component
navigation URLs, consolidated shared UI assets, and verified HTTP/navigation behavior.

No browser automation or VS Code integrated browser was used.

## Initial Docker inventory

- Stable Compose project: `rag-track-rag`
- Compose config: `/home/mikk/projects/rag_driver_work/docker-compose.yml`
- Working directory: `/home/mikk/projects/rag_driver_work`
- PostgreSQL: `rag-track-rag-postgres`
- Routing: `rag-track-rag-routing`
- Normal Core container: `rag-track-rag-core`
- Obsolete Core one-off: `rag-track-rag-core-run-4595df9d9707`
- Normal Generator container: `rag-track-rag-generator`

The one-off container was labeled `com.docker.compose.oneoff=True`, belonged to the
`rag-track-rag` project, and published port `127.0.0.1:18080`. It was stopped and removed.
No unrelated dispatcher containers were stopped or removed.

## Port ownership

- Port 8080 is owned by an unrelated `driver-dispatcher-backend-1` container.
- Core was standardized to public port `18080`, with internal port 8080 unchanged.
- Generator uses public port `18081`, with internal port 8081 unchanged.
- Routing uses `127.0.0.1:8002`.
- PostgreSQL remains unexposed by default on host.
- Reserved future ports are 18082 (Analyzer), 18083 (RAG), and 18084 (Evaluation).

## Persistent data

No active `PENDING`, `RUNNING`, or `CANCELLING` jobs existed before recreation.
The authoritative named PostgreSQL volume remained:
`rag_track_rag_postgres_data`.

Routing and cache volumes remained:

- `rag_track_rag_routing_map`
- `rag_track_rag_routing_tiles`
- `rag_track_rag_route_cache`
- `rag_track_rag_generator_staging`

Before recreation, Core reported 27 test environments. The populated verification test
`generator-session-04-final-smoke-8` remained at revision 2. After recreation, Core again
reported 27 tests and the same revision.

No persistent volume was deleted.

## Clean deployment

Executed:

```bash
docker compose down --remove-orphans
docker compose config --quiet
docker compose up -d --build --force-recreate --remove-orphans
docker compose ps
```

The first recreate attempt exposed an `.env` PostgreSQL password mismatch with the existing
database volume. The existing credential was restored in `.env`; no volume data was replaced.

## Final container state

Final observed container state:

| Service | Image ID | Public port | Status |
|---|---|---|---|
| Core | `sha256:4da4ae2e66feadd0e348c9551bef3a03eebde505547fe808bd286fe99dfbdae4` | 127.0.0.1:18080 | Healthy |
| Generator | `sha256:293154e81a9e78608623bcb43ae7264f7e59a202744c9c9b8f572baa0d66cab3` | 127.0.0.1:18081 | Healthy |
| PostgreSQL | `sha256:b0108689bf51bd54d3129130967d4adf7ba58b395a9ff6653aa598b5fe7d7ba3` | not published | Healthy |
| Routing | `sha256:4d3ef9f43e02307dec5dad9d32128c53d0ba03ba92935b541eabf53e37eeb6f9` | 127.0.0.1:8002 | Healthy |

The final project remains running.

## Navigation fixes

- Core links to `http://127.0.0.1:18081/`.
- Generator links to `http://127.0.0.1:18080/`.
- Core test details link to the selected test in Generator using `?test_id=`.
- Generator preselects the matching test environment.
- Generator job pages link to the corresponding Core test details page.
- Internal Docker DNS names remain service-to-service addresses only.
- Core and Generator active navigation states are explicit.

## Visual assets

`components/ui/design-system.css` is the authoritative shared CSS source copied into both
Docker images. HTMX is also copied from `components/ui/htmx.min.js`.
Generator-specific layout rules are isolated in `generator.css`.
Static URLs include `?v=20261125` cache-busting suffixes.

Verified HTTP asset responses:

- Core CSS: 200
- Core HTMX: 200
- Core component JS: 200
- Generator CSS: 200
- Generator HTMX: 200
- Generator component JS: 200
- Generator-specific CSS: 200

## HTTP and backend verification

- Core health: ready
- Generator health: ready
- Routing status: ready
- Core test count: 27
- Populated test revision: unchanged at revision 2
- Active jobs: none
- Core and Generator navigation HTML: 200
- Existing test details page: 200
- Existing completed job page: 200
- Test-detail-to-Generator selection: verified
- Shared static assets: 200

Browser DOM and visual verification was not executed. Chromium, Chrome, Playwright,
integrated browser tools, and browser-opening tools were not used.

## Remaining manual browser checklist

1. Open `http://127.0.0.1:18080/`.
2. Verify Core header, cards, table, pagination, and navigation.
3. Click Generator and verify `http://127.0.0.1:18081/`.
4. Click Core and verify return navigation.
5. Open an existing test and click “Open this test in Generator”.
6. Verify the test is preselected on Generator.
7. Open an existing generation job and verify status/result rendering.
8. Click “Open Core test details” and verify the same test opens.
9. Check desktop and mobile layouts.
10. Verify browser console/network has no missing assets or failed navigation requests.

## Persistent instructions

Future implementation sessions must not use integrated browser tools or launch browser
automation unless explicitly approved. `AGENTS.md` and
`.github/copilot-instructions.md` include this restriction.
