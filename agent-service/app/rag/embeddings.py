from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from ..config import Settings, get_settings

logger = logging.getLogger(__name__)


class EmbeddingConfigurationError(RuntimeError):
    pass


class SiliconFlowEmbeddingProvider:
    """Embedding provider backed by SiliconFlow's OpenAI-compatible API."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.api_key = (self.settings.siliconflow_api_key or "").strip()
        self.base_url = (self.settings.siliconflow_base_url or "https://api.siliconflow.cn/v1").rstrip("/")
        self.model = self.settings.siliconflow_embedding_model
        self.dimensions = int(self.settings.siliconflow_embedding_dimensions)
        self.timeout = max(1.0, float(self.settings.rag_http_timeout_seconds))
        self.max_retries = max(0, int(self.settings.rag_http_max_retries))

    def embed_query(self, text: str) -> list[float]:
        embeddings = self.embed_texts([text])
        return embeddings[0] if embeddings else []

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        clean_texts = [str(text or "").strip() for text in texts]
        if any(not text for text in clean_texts):
            raise ValueError("Embedding input must not contain empty text")
        if not clean_texts:
            return []
        if not self.api_key:
            raise EmbeddingConfigurationError("SILICONFLOW_API_KEY is not configured")

        payload: dict[str, Any] = {
            "model": self.model,
            "input": clean_texts,
            "encoding_format": "float",
        }
        if self.dimensions > 0 and self._supports_dimensions():
            payload["dimensions"] = self.dimensions

        last_error: str | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return self._request_embeddings(payload)
            except Exception as exc:
                last_error = str(exc)
                retryable = self._is_retryable(exc)
                logger.warning(
                    "rag.embedding.siliconflow_failed attempt=%s/%s retryable=%s error=%s",
                    attempt + 1,
                    self.max_retries + 1,
                    retryable,
                    exc,
                )
                if not retryable or attempt >= self.max_retries:
                    break
                time.sleep(min(4.0, 0.5 * (2 ** attempt)))
        raise RuntimeError(f"SiliconFlow embedding request failed: {last_error}")

    def _request_embeddings(self, payload: dict[str, Any]) -> list[list[float]]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=self.timeout, trust_env=True) as client:
            response = client.post(f"{self.base_url}/embeddings", headers=headers, json=payload)
            if response.is_error:
                detail = response.text[:1000]
                trace_id = response.headers.get("x-siliconcloud-trace-id") or ""
                message = (
                    f"SiliconFlow embeddings HTTP {response.status_code}: {detail}"
                    + (f" trace_id={trace_id}" if trace_id else "")
                )
                raise httpx.HTTPStatusError(message, request=response.request, response=response)
            data = response.json()

        rows = data.get("data")
        if not isinstance(rows, list):
            raise ValueError("SiliconFlow embeddings response missing data list")
        rows = sorted(rows, key=lambda row: int(row.get("index", 0)) if isinstance(row, dict) else 0)
        embeddings: list[list[float]] = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("embedding"), list):
                raise ValueError("SiliconFlow embeddings response contains invalid embedding row")
            vector = [float(value) for value in row["embedding"]]
            if self.dimensions > 0 and len(vector) != self.dimensions:
                raise ValueError(f"Embedding dimension mismatch: expected {self.dimensions}, got {len(vector)}")
            embeddings.append(vector)
        expected = len(payload.get("input") or [])
        if len(embeddings) != expected:
            raise ValueError(f"Embedding count mismatch: expected {expected}, got {len(embeddings)}")
        return embeddings

    def _supports_dimensions(self) -> bool:
        return self.model.startswith("Qwen/Qwen3-Embedding-")

    @staticmethod
    def _is_retryable(exc: Exception) -> bool:
        if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
            return True
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code == 429 or exc.response.status_code >= 500
        return False
