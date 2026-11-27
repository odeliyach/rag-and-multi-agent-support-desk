"""Offline tests for the Groq (native) component: no network, ChatGroq's own calls are faked."""

import asyncio
import copy
import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("lfx", reason="Langflow (lfx) is not installed; run these tests in the Langflow environment")
pytest.importorskip("langchain_groq")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from langchain_groq import ChatGroq  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "groq_model", Path(__file__).resolve().parent.parent / "components" / "support_desk" / "groq_model.py"
)
groq_model = importlib.util.module_from_spec(_spec)
sys.modules["groq_model"] = groq_model
_spec.loader.exec_module(groq_model)


class GroqError(Exception):
    """Shaped like groq.BadRequestError: a message and a parsed body."""

    def __init__(self, message, body=None):
        super().__init__(message)
        self.body = body


REJECTED = GroqError(
    "Error code: 400 - Tool call validation failed: attempted to call tool "
    "'response_agent<|channel|>commentary' which was not in request.tools",
    {"error": {"code": "tool_use_failed", "type": "invalid_request_error",
               "failed_generation": '{"name": "response_agent<|channel|>commentary"}'}},
)
OK = ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])


def fake_generate(errors):
    """Replaces ChatGroq's call: raises the given errors in order, then succeeds. Records kwargs."""
    calls = []

    def _sync(self, messages, stop=None, run_manager=None, **kwargs):
        calls.append(kwargs)
        if len(calls) <= len(errors):
            raise errors[len(calls) - 1]
        return OK

    async def _async(self, messages, stop=None, run_manager=None, **kwargs):
        return _sync(self, messages, stop, run_manager, **kwargs)

    return calls, _sync, _async


def model():
    return groq_model.ShareableChatGroq(model="openai/gpt-oss-120b", api_key="test-key", temperature=0.1)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_rejected_tool_call_is_asked_again_at_a_higher_temperature(monkeypatch, mode):
    calls, sync, asyn = fake_generate([REJECTED])
    monkeypatch.setattr(ChatGroq, "_generate", sync)
    monkeypatch.setattr(ChatGroq, "_agenerate", asyn)
    messages = [HumanMessage(content="hi")]
    if mode == "sync":
        result = model()._generate(messages, tool_choice="auto")
    else:
        result = asyncio.run(model()._agenerate(messages, tool_choice="auto"))
    assert result is OK
    assert len(calls) == 2
    assert "temperature" not in calls[0]  # first attempt: the node's own setting
    assert calls[1] == {"tool_choice": "auto", "temperature": groq_model.RETRY_TEMPERATURE}


def test_gives_up_after_the_retry_limit(monkeypatch):
    calls, sync, asyn = fake_generate([REJECTED] * (groq_model.TOOL_CALL_RETRIES + 1))
    monkeypatch.setattr(ChatGroq, "_agenerate", asyn)
    with pytest.raises(GroqError):
        asyncio.run(model()._agenerate([HumanMessage(content="hi")]))
    assert len(calls) == groq_model.TOOL_CALL_RETRIES + 1


@pytest.mark.parametrize("error", [
    GroqError("Error code: 401 - invalid api key", {"error": {"code": "invalid_api_key"}}),
    GroqError("Error code: 429 - rate limit", {"error": {"code": "rate_limit_exceeded"}}),
    TimeoutError("timed out"),
])
def test_other_errors_are_not_retried_here(monkeypatch, error):
    calls, sync, asyn = fake_generate([error])
    monkeypatch.setattr(ChatGroq, "_agenerate", asyn)
    with pytest.raises(type(error)):
        asyncio.run(model()._agenerate([HumanMessage(content="hi")]))
    assert len(calls) == 1


@pytest.mark.parametrize("error,expected", [
    (REJECTED, True),
    (GroqError("Error code: 400 - {'error': {'code': 'tool_use_failed'}}"), True),  # no parsed body
    (GroqError("Error code: 400 - bad request", {"error": {"code": "invalid_request"}}), False),
    (ValueError("something else"), False),
])
def test_is_rejected_tool_call(error, expected):
    assert groq_model.is_rejected_tool_call(error) is expected


def test_deep_copy_shares_the_client():
    m = model()
    assert copy.deepcopy(m) is m


def test_component_builds_a_non_streaming_model():
    component = groq_model.GroqNativeModelComponent()
    component.set(model_name="openai/gpt-oss-120b", api_key="test-key", temperature=0.1, max_retries=5, timeout=60)
    built = component.build_model()
    assert isinstance(built, groq_model.ShareableChatGroq)
    assert built.disable_streaming is True
    assert (built.temperature, built.max_retries, built.request_timeout) == (0.1, 5, 60)
