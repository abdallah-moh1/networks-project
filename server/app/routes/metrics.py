"""Unauthenticated telemetry endpoints for live monitoring and client metric batches."""

from __future__ import annotations

from typing import Literal

from app.metrics import metrics_collector
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_CLIENT_BATCH_SIZE = 500

ClientMetricName = Literal[
    "http_rtt_ms",
    "server_ack_ms",
    "delivery_ack_ms",
    "ws_ping_rtt_ms",
    "encrypt_ms",
    "decrypt_ms",
    "plaintext_bytes",
    "ciphertext_bytes",
]


class ClientMetricSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ClientMetricName
    value: float = Field(ge=0.0, allow_inf_nan=False)

    @field_validator("value", mode="before")
    @classmethod
    def reject_non_numeric_and_bool(cls, raw: object) -> float:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError("value must be a finite non-negative number.")
        return float(raw)


class ClientMetricsBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    samples: list[ClientMetricSample] = Field(
        min_length=1,
        max_length=MAX_CLIENT_BATCH_SIZE,
    )


router = APIRouter(prefix="/metrics", tags=["metrics"])


@router.get("")
async def get_metrics():
    """Return the current rolling telemetry snapshot (open for /metrics dashboard)."""
    return metrics_collector.snapshot()


@router.post("/client")
async def ingest_client_metrics(payload: ClientMetricsBatch):
    """Validate and record a batch of browser-measured latency and payload samples."""
    for sample in payload.samples:
        metrics_collector.record_client_sample(sample.name, sample.value)
    return {"accepted": len(payload.samples)}


@router.post("/reset")
async def reset_metrics():
    """Reset rolling telemetry counters while preserving live connection count."""
    metrics_collector.reset()
    return {"status": "reset", "snapshot": metrics_collector.snapshot()}
