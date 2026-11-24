"""GeminiEmbedder behaviour with the SDK client mocked out (no network)."""

from types import SimpleNamespace

import pytest

from docindex.embeddings import GeminiEmbedder, l2_normalize
from docindex.errors import EmbeddingError


class FakeModels:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    def embed_content(self, *, model, contents, config):
        self.calls.append((model, list(contents), config))
        return self.behaviour(len(self.calls), contents, config)


def make_embedder(behaviour, dims=4, batch_size=100, monkeypatch=None):
    embedder = GeminiEmbedder(api_key="secret-key-123", dimensions=dims, batch_size=batch_size, max_retries=2)
    embedder._client = SimpleNamespace(models=FakeModels(behaviour))
    if monkeypatch:
        monkeypatch.setattr("docindex.embeddings.time.sleep", lambda s: None)
    return embedder


def ok_response(_n, contents, _config, dims=4):
    return SimpleNamespace(embeddings=[SimpleNamespace(values=[3.0, 4.0] + [0.0] * (dims - 2)) for _ in contents])


def api_error(code, message):
    from google.genai import errors

    return errors.ClientError(code, {"error": {"code": code, "message": message, "status": "X"}})


def test_l2_normalize():
    assert l2_normalize([3.0, 4.0]) == [0.6, 0.8]
    with pytest.raises(EmbeddingError):
        l2_normalize([0.0, 0.0])


def test_batches_and_task_types():
    embedder = make_embedder(ok_response, batch_size=2)
    vectors = embedder.embed_documents(["a", "b", "c"])
    calls = embedder._client.models.calls
    assert len(vectors) == 3 and len(calls) == 2  # batches of 2 + 1
    assert calls[0][2].task_type == "RETRIEVAL_DOCUMENT" and calls[0][2].output_dimensionality == 4
    assert vectors[0][:2] == [0.6, 0.8]  # normalized
    embedder.embed_query("q")
    assert calls[-1][2].task_type == "RETRIEVAL_QUERY"


def test_retries_on_rate_limit_then_succeeds(monkeypatch):
    def flaky(n, contents, config):
        if n == 1:
            raise api_error(429, "Resource exhausted")
        return ok_response(n, contents, config)

    embedder = make_embedder(flaky, monkeypatch=monkeypatch)
    assert len(embedder.embed_documents(["a"])) == 1
    assert len(embedder._client.models.calls) == 2


def test_retry_delay_uses_server_hint_then_backoff():
    from docindex.embeddings import retry_delay

    hinted = api_error(429, "Quota exceeded")
    hinted.details = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                             "retryDelay": "37s"}]}}
    assert retry_delay(hinted, 0) == 38
    plain = api_error(429, "Quota exceeded")
    assert [retry_delay(plain, a) for a in range(5)] == [2, 4, 8, 16, 30]


def test_daily_quota_is_not_retried(monkeypatch):
    """Real error shape seen on the free tier: retrying for a minute cannot help."""
    def daily_quota(n, contents, config):
        err = api_error(429, "Embed content requests per day limit exceeded on Free Tier.")
        err.details = {"error": {"details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
             "violations": [{"quotaId": "EmbedContentRequestsPerDayPerUserPerProjectPerModel-FreeTier"}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "49294s"},
        ]}}
        raise err

    embedder = make_embedder(daily_quota, monkeypatch=monkeypatch)
    with pytest.raises(EmbeddingError, match="1,000 embeddings per day") as info:
        embedder.embed_documents(["a"])
    assert "13.7 hours" in str(info.value)
    assert len(embedder._client.models.calls) == 1  # no retries


def test_gives_up_after_max_retries(monkeypatch):
    def always_429(n, contents, config):
        raise api_error(429, "Resource exhausted")

    embedder = make_embedder(always_429, monkeypatch=monkeypatch)
    with pytest.raises(EmbeddingError, match="quota"):
        embedder.embed_documents(["a"])
    assert len(embedder._client.models.calls) == 3  # 1 try + 2 retries


def test_invalid_key_is_not_retried_and_not_leaked(monkeypatch):
    def bad_key(n, contents, config):
        raise api_error(400, "API key not valid: secret-key-123")

    embedder = make_embedder(bad_key, monkeypatch=monkeypatch)
    with pytest.raises(EmbeddingError) as info:
        embedder.embed_documents(["a"])
    assert "GEMINI_API_KEY" in str(info.value) and "secret-key-123" not in str(info.value)
    assert len(embedder._client.models.calls) == 1


def test_wrong_dimension_or_count_is_rejected():
    embedder = make_embedder(lambda n, c, cfg: ok_response(n, c, cfg, dims=3))
    with pytest.raises(EmbeddingError, match="dimensions"):
        embedder.embed_documents(["a"])
    embedder = make_embedder(lambda n, c, cfg: SimpleNamespace(embeddings=[]))
    with pytest.raises(EmbeddingError, match="expected 1 vectors"):
        embedder.embed_documents(["a"])
