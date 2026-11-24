"""Embedding generation with Google's ``gemini-embedding-001`` model.

Documents and queries are embedded with different task types
(``RETRIEVAL_DOCUMENT`` vs ``RETRIEVAL_QUERY``), which is what the model
expects for asymmetric search and improves retrieval quality.
"""

from __future__ import annotations

import logging
import math
import re
import time
from typing import Protocol, Sequence

from .config import EMBEDDING_DIM, EMBEDDING_MODEL
from .errors import EmbeddingError

log = logging.getLogger(__name__)

#: Maximum number of texts sent in one embed request.
BATCH_SIZE = 100
#: Retries for transient failures (rate limit, server error, network). With the backoff
#: below (2, 4, 8, 16, 30 s) this waits about a minute in total, which covers the
#: per-minute quotas of the Gemini free tier.
MAX_RETRIES = 5
MAX_RETRY_DELAY = 60
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
# Google returns the suggested wait in the error details, e.g. "retryDelay": "37s".
_RETRY_DELAY_HINT = re.compile(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s")


def _error_text(exc: Exception) -> str:
    return f"{getattr(exc, 'details', '')} {exc}"


def retry_hint_seconds(exc: Exception) -> float | None:
    """The server's suggested wait in seconds, if the error carries one."""
    match = _RETRY_DELAY_HINT.search(_error_text(exc))
    return float(match.group(1)) if match else None


def is_long_quota_block(exc: Exception) -> bool:
    """True for quota errors that waiting a minute cannot fix (e.g. the free tier's
    1,000 embeddings per day). Retrying those only wastes the user's time."""
    hint = retry_hint_seconds(exc)
    return "PerDay" in _error_text(exc) or (hint is not None and hint > MAX_RETRY_DELAY)


def retry_delay(exc: Exception, attempt: int) -> float:
    """Seconds to wait before retry number ``attempt`` (0-based).

    Uses the server's ``retryDelay`` hint when present, otherwise exponential backoff.
    """
    hint = retry_hint_seconds(exc)
    if hint is not None:
        return min(hint + 1, MAX_RETRY_DELAY)
    return min(2 ** (attempt + 1), 30)


class Embedder(Protocol):
    """Anything that turns text into vectors. Lets tests use a fake without network access."""

    model_name: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def l2_normalize(vector: Sequence[float]) -> list[float]:
    """Scale a vector to unit length. Google recommends this for dimensions below 3072."""
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        raise EmbeddingError("The embedding API returned an all-zero vector.")
    return [v / norm for v in vector]


class GeminiEmbedder:
    """Thin wrapper around the ``google-genai`` SDK with batching, retries and clean errors."""

    def __init__(
        self,
        api_key: str,
        model: str = EMBEDDING_MODEL,
        dimensions: int = EMBEDDING_DIM,
        batch_size: int = BATCH_SIZE,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        from google import genai

        self._api_key = api_key
        self._client = genai.Client(api_key=api_key)
        self.model_name = model
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.max_retries = max_retries

    # Public API ------------------------------------------------------------ #
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = list(texts[i : i + self.batch_size])
            vectors.extend(self._embed(batch, task_type="RETRIEVAL_DOCUMENT"))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], task_type="RETRIEVAL_QUERY")[0]

    # Internals ------------------------------------------------------------- #
    def _embed(self, batch: list[str], task_type: str) -> list[list[float]]:
        from google.genai import types

        config = types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dimensions)
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.models.embed_content(
                    model=self.model_name, contents=batch, config=config
                )
                return self._parse(response, expected=len(batch))
            except EmbeddingError:
                raise
            except Exception as exc:  # noqa: BLE001 - classified below
                retryable, message = self._classify(exc)
                if retryable and attempt < self.max_retries:
                    delay = retry_delay(exc, attempt)
                    log.warning("%s; waiting %.0fs before retry %d of %d...",
                                message[0].upper() + message[1:], delay, attempt + 1, self.max_retries)
                    time.sleep(delay)
                    continue
                if retryable:
                    message += f", still failing after {self.max_retries} retries. Wait a minute and try again"
                raise EmbeddingError(f"Embedding failed: {message}.") from None
        raise AssertionError("unreachable")  # pragma: no cover

    def _parse(self, response, expected: int) -> list[list[float]]:
        embeddings = getattr(response, "embeddings", None) or []
        if len(embeddings) != expected:
            raise EmbeddingError(
                f"Embedding failed: expected {expected} vectors, the API returned {len(embeddings)}."
            )
        vectors = []
        for emb in embeddings:
            values = list(emb.values or [])
            if len(values) != self.dimensions:
                raise EmbeddingError(
                    f"Embedding failed: expected {self.dimensions} dimensions, got {len(values)}."
                )
            vectors.append(l2_normalize(values))
        return vectors

    def _classify(self, exc: Exception) -> tuple[bool, str]:
        """Return (is_retryable, safe user-facing message). Never includes the API key."""
        from google.genai import errors as genai_errors

        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            detail = self._redact(str(getattr(exc, "message", "") or exc))
            if code in (400, 401, 403) and ("API key" in detail or "API_KEY" in detail or code in (401, 403)):
                return False, "the Gemini API rejected the API key. Check GEMINI_API_KEY in your .env file"
            if code == 429 and is_long_quota_block(exc):
                hint = retry_hint_seconds(exc)
                when = f" It resets in about {hint / 3600:.1f} hours." if hint else ""
                return False, (
                    "the Gemini API quota for this key is used up (the free tier allows "
                    f"1,000 embeddings per day).{when} Try again later, or enable billing for the key"
                )
            if code == 429:
                return True, "Gemini rate limit or quota reached (HTTP 429)"
            return code in _RETRYABLE_STATUS, f"Gemini API error {code}: {detail[:300].rstrip('.')}"

        # Network-level failures (DNS, connection refused, timeouts) from httpx.
        name = type(exc).__name__
        if any(k in name for k in ("Connect", "Timeout", "Network", "Transport")):
            return True, f"network error while calling the Gemini API ({name})"
        return False, f"{name}: {self._redact(str(exc))[:300]}"

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key, "***") if self._api_key else text
