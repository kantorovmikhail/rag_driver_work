import httpx
from .settings import settings


class CoreClient:
    def __init__(self) -> None:
        self.base_url = settings.core_url.rstrip("/")
        self.timeout = httpx.Timeout(20.0)

    def _request(self, method: str, path: str, **kwargs):
        response = httpx.request(
            method,
            f"{self.base_url}{path}",
            timeout=self.timeout,
            **kwargs,
        )
        if response.status_code >= 400:
            try:
                detail = response.json()
            except Exception:
                detail = {"message": response.text}
            raise RuntimeError(detail)
        return response

    def health(self) -> bool:
        try:
            return self._request("GET", "/health/ready").status_code == 200
        except Exception:
            return False

    def list_tests(self, limit: int = 100):
        return self._request("GET", "/api/v1/tests", params={"limit": limit}).json()

    def get_test(self, test_id: str):
        return self._request("GET", f"/api/v1/tests/{test_id}").json()

    def get_statistics(self, test_id: str):
        return self._request("GET", f"/api/v1/tests/{test_id}/statistics").json()

    def create_job(self, test_id: str, job_type: str, configuration: dict):
        return self._request("POST", "/api/v1/jobs", json={
            "test_id": test_id,
            "component": "generator",
            "job_type": job_type,
            "configuration": configuration,
        }).json()

    def start_job(self, job_id: str, worker_id: str, lease_token: str):
        return self._request("POST", f"/api/v1/jobs/{job_id}/start", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
        }).json()

    def progress(self, job_id: str, worker_id: str, lease_token: str, progress: float, result=None, error=None):
        payload = {
            "worker_id": worker_id,
            "lease_token": lease_token,
            "progress": progress,
        }
        if result is not None:
            payload["result"] = result
        if error is not None:
            payload["error_details"] = error
        return self._request("POST", f"/api/v1/jobs/{job_id}/progress", json=payload).json()

    def heartbeat(self, job_id: str, worker_id: str, lease_token: str):
        return self._request("POST", f"/api/v1/jobs/{job_id}/heartbeat", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
        }).json()

    def cancel(self, job_id: str):
        return self._request("POST", f"/api/v1/jobs/{job_id}/cancel").json()

    def get_job(self, job_id: str):
        return self._request("GET", f"/api/v1/jobs/{job_id}").json()

    def publish(self, test_id: str, job_id: str, worker_id: str, lease_token: str, mode: str, publication: dict):
        return self._request(
            "POST",
            f"/api/v1/tests/{test_id}/jobs/{job_id}/publish",
            json={
                "worker_id": worker_id,
                "lease_token": lease_token,
                "mode": mode,
                "publication": publication,
            },
        ).json()

    def complete(self, job_id: str, worker_id: str, lease_token: str, result: dict):
        return self._request("POST", f"/api/v1/jobs/{job_id}/complete", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
            "result": result,
        }).json()

    def fail(self, job_id: str, worker_id: str, lease_token: str, error: dict):
        return self._request("POST", f"/api/v1/jobs/{job_id}/fail", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
            "error_details": error,
        }).json()

    def cancel_confirm(self, job_id: str, worker_id: str, lease_token: str):
        return self._request("POST", f"/api/v1/jobs/{job_id}/cancel-confirm", json={
            "worker_id": worker_id,
            "lease_token": lease_token,
        }).json()
