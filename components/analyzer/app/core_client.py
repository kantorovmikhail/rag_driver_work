from typing import Any

import httpx

from .config import settings


class CoreClient:
    def __init__(self) -> None:
        self.base_url = settings.core_url.rstrip("/")
        self.timeout = httpx.Timeout(30.0)

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = httpx.request(
            method,
            f"{self.base_url}{path}",
            timeout=self.timeout,
            **kwargs,
        )
        if response.status_code >= 400:
            try:
                details = response.json()
            except ValueError:
                details = {"message": response.text[:1000]}
            raise CoreRequestError(response.status_code, details)
        if not response.content:
            return None
        return response.json()

    def health(self) -> bool:
        try:
            return self.request("GET", "/health/ready") is not None
        except (httpx.HTTPError, CoreRequestError):
            return False

    def get_test(self, test_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/tests/{test_id}")

    def get_directory(self, test_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/tests/{test_id}/drivers")

    def create_job(self, test_id: str, configuration: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/v1/jobs", json={
            "test_id": test_id,
            "component": "analyzer",
            "job_type": "ANALYSIS_RUN",
            "configuration": configuration,
        })

    def register_run(
        self,
        test_id: str,
        job: dict[str, Any],
        run_id: str,
        configuration: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{test_id}/analysis-runs/register",
            json={
                "job_id": job["id"],
                "worker_id": job["worker_id"],
                "lease_token": job["lease_token"],
                "analysis_run_id": run_id,
                "configuration": configuration,
            },
        )

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/jobs/{job_id}")

    def start_job(self, job_id: str, worker_id: str, lease_token: str) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job_id}/start", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
        })

    def progress(
        self, job_id: str, worker_id: str, lease_token: str,
        progress: float, result: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job_id}/progress", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
            "progress": progress,
            "result": result,
        })

    def heartbeat(self, job_id: str, worker_id: str, lease_token: str) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job_id}/heartbeat", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
        })

    def cancel(self, job_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/v1/jobs/{job_id}/cancel")

    def publish(
        self, test_id: str, job: dict[str, Any], run_id: str,
        publication: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{test_id}/jobs/{job['id']}/publish-analysis/{run_id}",
            json={
                "worker_id": job["worker_id"],
                "lease_token": job["lease_token"],
                "publication": publication,
            },
        )

    def finish(
        self, test_id: str, job: dict[str, Any], run_id: str,
        status: str, error_details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{test_id}/analysis-runs/{run_id}/finish",
            json={
                "job_id": job["id"],
                "worker_id": job["worker_id"],
                "lease_token": job["lease_token"],
                "status": status,
                "error_details": error_details or {},
            },
        )

    def activate(self, test_id: str, run_id: str, corpus_id: str) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/v1/tests/{test_id}/active-analysis",
            json={"analysis_run_id": run_id, "corpus_id": corpus_id},
        )


class CoreRequestError(RuntimeError):
    def __init__(self, status_code: int, details: Any) -> None:
        self.status_code = status_code
        self.details = details
        super().__init__(f"Core request failed with HTTP {status_code}: {details}")

