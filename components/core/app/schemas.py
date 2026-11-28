from typing import Optional
from uuid import UUID
from pydantic import BaseModel, Field


class CreateTestRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=2000)


class CreateJobRequest(BaseModel):
    test_id: str
    component: str
    job_type: str = Field(min_length=1, max_length=64)
    configuration: dict = Field(default_factory=dict)


class ProgressUpdate(BaseModel):
    worker_id: str
    lease_token: str
    progress: float = Field(ge=0, le=100)
    result: Optional[dict] = None
    error_details: Optional[dict] = None


class HeartbeatRequest(BaseModel):
    worker_id: str
    lease_token: str


class WorkerRequest(BaseModel):
    worker_id: str
    lease_token: str
    result: Optional[dict] = None
    error_details: Optional[dict] = None


class PublishDatasetRequest(BaseModel):
    mode: str
    worker_id: str
    lease_token: str
    publication: dict = Field(default_factory=dict)


class RegisterAnalysisRunRequest(BaseModel):
    job_id: str
    worker_id: str
    lease_token: str
    analysis_run_id: str
    configuration: dict = Field(default_factory=dict)


class PublishAnalysisRunRequest(BaseModel):
    worker_id: str
    lease_token: str
    publication: dict = Field(default_factory=dict)


class FinishAnalysisRunRequest(BaseModel):
    job_id: str
    worker_id: str
    lease_token: str
    status: str
    error_details: Optional[dict] = None


class ActivateAnalysisRequest(BaseModel):
    analysis_run_id: str
    corpus_id: str


class RegisterEmbeddingRunRequest(BaseModel):
    job_id: UUID
    worker_id: UUID
    lease_token: UUID
    embedding_run_id: UUID
    corpus_id: UUID
    configuration: dict = Field(default_factory=dict)


class PublishEmbeddingRunRequest(BaseModel):
    worker_id: UUID
    lease_token: UUID
    embedding_index_id: UUID


class FinishEmbeddingRunRequest(BaseModel):
    job_id: UUID
    worker_id: UUID
    lease_token: UUID
    status: str
    error_details: Optional[dict] = None
