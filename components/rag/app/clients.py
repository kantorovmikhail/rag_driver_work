from typing import Any
import uuid

import httpx

from config import settings


class ServiceRequestError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.safe_message = message
        super().__init__(message)


class _JsonClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(10.0, connect=3.0)

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = httpx.request(
                method,
                f"{self.base_url}{path}",
                timeout=self.timeout,
                **kwargs,
            )
        except httpx.TimeoutException as error:
            raise ServiceRequestError(503, "DEPENDENCY_TIMEOUT", "A required service timed out.") from error
        except httpx.HTTPError as error:
            raise ServiceRequestError(503, "DEPENDENCY_UNAVAILABLE", "A required service is unavailable.") from error
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            code = body.get("code") if isinstance(body, dict) else None
            message = body.get("message") if isinstance(body, dict) else None
            raise ServiceRequestError(
                response.status_code,
                code if isinstance(code, str) else "DEPENDENCY_REQUEST_FAILED",
                message if isinstance(message, str) else "A required service rejected the request.",
            )
        return response.json() if response.content else None


class CoreClient(_JsonClient):
    def __init__(self) -> None:
        super().__init__(settings.core_url)

    def list_tests(self) -> list[dict[str, Any]]:
        result = self.request("GET", "/api/v1/tests", params={"limit": 100})
        return result.get("items", [])

    def list_jobs(self, test_id: str) -> list[dict[str, Any]]:
        result = self.request(
            "GET",
            "/api/v1/jobs",
            params={"test_id": str(uuid.UUID(test_id)), "limit": 100},
        )
        return result.get("items", [])

    def get_test(self, test_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/tests/{uuid.UUID(test_id)}")

    def get_drivers(self, test_id: str) -> dict[str, Any]:
        return self.request(
            "GET",
            f"/api/v1/tests/{uuid.UUID(test_id)}/drivers",
        )

    def create_job(self, test_id: str, configuration: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/v1/jobs", json={
            "test_id": str(uuid.UUID(test_id)),
            "component": "rag",
            "job_type": "EMBEDDING_INGESTION",
            "configuration": configuration,
        })

    def register_embedding_run(
        self,
        test_id: str,
        job: dict[str, Any],
        run_id: str,
        corpus_id: str,
        configuration: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{uuid.UUID(test_id)}/embedding-runs/register",
            json={
                "job_id": job["id"],
                "worker_id": job["worker_id"],
                "lease_token": job["lease_token"],
                "embedding_run_id": run_id,
                "corpus_id": corpus_id,
                "configuration": configuration,
            },
        )

    def start_job(self, job: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job['id']}/start", json={
            "worker_id": job["worker_id"],
            "lease_token": job["lease_token"],
        })

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/jobs/{uuid.UUID(job_id)}")

    def heartbeat(self, job: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job['id']}/heartbeat", json={
            "worker_id": job["worker_id"],
            "lease_token": job["lease_token"],
        })

    def progress(
        self,
        job: dict[str, Any],
        progress: float,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job['id']}/progress", json={
            "worker_id": job["worker_id"],
            "lease_token": job["lease_token"],
            "progress": progress,
            "result": result,
        })

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{uuid.UUID(job_id)}/cancel")

    def publish_embedding_run(
        self,
        test_id: str,
        job: dict[str, Any],
        run_id: str,
        index_id: str,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{uuid.UUID(test_id)}/jobs/{job['id']}/publish-embedding/{run_id}",
            json={
                "worker_id": job["worker_id"],
                "lease_token": job["lease_token"],
                "embedding_index_id": index_id,
            },
        )

    def finish_embedding_run(
        self,
        test_id: str,
        job: dict[str, Any],
        run_id: str,
        status: str,
        error_details: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{uuid.UUID(test_id)}/embedding-runs/{run_id}/finish",
            json={
                "job_id": job["id"],
                "worker_id": job["worker_id"],
                "lease_token": job["lease_token"],
                "status": status,
                "error_details": error_details,
            },
        )

    def fail_unregistered_job(
        self, job: dict[str, Any], error_details: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job['id']}/fail", json={
            "worker_id": job["worker_id"],
            "lease_token": job["lease_token"],
            "error_details": error_details,
        })


class AnalyzerClient(_JsonClient):
    def __init__(self) -> None:
        super().__init__(settings.analyzer_url)

    def list_corpora(self, test_id: str) -> list[dict[str, Any]]:
        test_id = str(uuid.UUID(test_id))
        page = 1
        corpora: list[dict[str, Any]] = []
        while True:
            result = self.request(
                "GET",
                f"/api/v1/tests/{test_id}/analysis-runs",
                params={"page": page, "page_size": 100},
            )
            for run in result.get("items", []):
                if (
                    run.get("status") != "COMPLETED"
                    or run.get("publication_status") != "PUBLISHED"
                ):
                    continue
                for item in run.get("corpora", []):
                    corpus = item.get("corpus")
                    if not isinstance(corpus, dict):
                        continue
                    corpora.append({
                        **corpus,
                        "analysis_run_id": run.get("analysis_run_id"),
                        "corpus_valid": item.get("corpus_valid", False),
                        "corpus_stale_reasons": item.get("corpus_stale_reasons", []),
                    })
            if page * result.get("page_size", 100) >= result.get("total", 0):
                break
            page += 1
        unique_corpora: dict[str, dict[str, Any]] = {}
        for corpus in corpora:
            corpus_id = corpus.get("corpus_id")
            if isinstance(corpus_id, str):
                unique_corpora.setdefault(corpus_id, corpus)
        corpora = list(unique_corpora.values())
        active = self.request("GET", f"/api/v1/tests/{test_id}/active-analysis")
        active_corpus_id = None
        if active.get("active"):
            active_corpus_id = (active.get("selection") or {}).get("corpus_id")
        for corpus in corpora:
            corpus["is_active"] = str(corpus.get("corpus_id")) == str(active_corpus_id)
        return corpora

    def find_corpus(self, test_id: str, corpus_id: str) -> dict[str, Any] | None:
        canonical_id = str(uuid.UUID(corpus_id))
        return next(
            (
                corpus for corpus in self.list_corpora(test_id)
                if str(corpus.get("corpus_id")) == canonical_id
            ),
            None,
        )

    def list_run_events(
        self,
        test_id: str,
        run_id: str,
        *,
        driver_id: str | None = None,
        event_type: str | None = None,
        start_at: str | None = None,
        end_at: str | None = None,
        evidence_quality: str | None = None,
        maximum_rows: int = 5000,
    ) -> list[dict[str, Any]]:
        test_id = str(uuid.UUID(test_id))
        run_id = str(uuid.UUID(run_id))
        params: dict[str, Any] = {"page_size": 100}
        for key, value in (
            ("driver_id", driver_id),
            ("event_type", event_type),
            ("start_at", start_at),
            ("end_at", end_at),
            ("evidence_quality", evidence_quality),
        ):
            if value is not None:
                params[key] = value
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            result = self.request(
                "GET",
                f"/api/v1/tests/{test_id}/analysis-runs/{run_id}/events",
                params={**params, "page": page},
            )
            items = result.get("items")
            total = result.get("total")
            page_size = result.get("page_size")
            if (
                not isinstance(items, list)
                or isinstance(total, bool)
                or not isinstance(total, int)
                or isinstance(page_size, bool)
                or not isinstance(page_size, int)
                or total < 0
                or page_size < 1
            ):
                raise ServiceRequestError(
                    502,
                    "INVALID_ANALYZER_RESPONSE",
                    "Analyzer returned an invalid paginated event response.",
                )
            if total > maximum_rows:
                raise ServiceRequestError(
                    422,
                    "STRUCTURED_EVIDENCE_LIMIT_EXCEEDED",
                    "The matching event set exceeds the safe aggregation limit.",
                )
            rows.extend(item for item in items if isinstance(item, dict))
            if len(rows) >= total:
                return rows
            if not items:
                raise ServiceRequestError(
                    502,
                    "INCOMPLETE_ANALYZER_RESPONSE",
                    "Analyzer returned an incomplete paginated event response.",
                )
            page += 1

    def list_corpus_documents(
        self,
        test_id: str,
        corpus_id: str,
        *,
        driver_id: str | None = None,
        document_type: str | None = None,
        event_type: str | None = None,
        start_at: str | None = None,
        end_at: str | None = None,
        evidence_quality: str | None = None,
        maximum_rows: int = 10000,
    ) -> list[dict[str, Any]]:
        test_id = str(uuid.UUID(test_id))
        corpus_id = str(uuid.UUID(corpus_id))
        params: dict[str, Any] = {"page_size": 100}
        for key, value in (
            ("driver_id", driver_id),
            ("document_type", document_type),
            ("event_type", event_type),
            ("start_at", start_at),
            ("end_at", end_at),
            ("evidence_quality", evidence_quality),
        ):
            if value is not None:
                params[key] = value
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            result = self.request(
                "GET",
                f"/api/v1/tests/{test_id}/corpora/{corpus_id}/documents",
                params={**params, "page": page},
            )
            items = result.get("items")
            total = result.get("total")
            page_size = result.get("page_size")
            if (
                not isinstance(items, list)
                or isinstance(total, bool)
                or not isinstance(total, int)
                or isinstance(page_size, bool)
                or not isinstance(page_size, int)
                or total < 0
                or page_size < 1
            ):
                raise ServiceRequestError(
                    502,
                    "INVALID_ANALYZER_RESPONSE",
                    "Analyzer returned an invalid paginated document response.",
                )
            if total > maximum_rows:
                raise ServiceRequestError(
                    422,
                    "STRUCTURED_EVIDENCE_LIMIT_EXCEEDED",
                    "The matching document set exceeds the safe aggregation limit.",
                )
            rows.extend(item for item in items if isinstance(item, dict))
            if len(rows) >= total:
                return rows
            if not items:
                raise ServiceRequestError(
                    502,
                    "INCOMPLETE_ANALYZER_RESPONSE",
                    "Analyzer returned an incomplete paginated document response.",
                )
            page += 1
