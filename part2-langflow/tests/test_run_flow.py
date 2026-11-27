"""Offline tests for scripts/run_flow.py (input validation and response parsing)."""

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "run_flow", Path(__file__).resolve().parent.parent / "scripts" / "run_flow.py"
)
run_flow = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_flow)


@pytest.mark.parametrize("message", ["", "   ", "x" * 2001])
def test_invalid_messages_are_rejected_before_sending(message):
    with pytest.raises(run_flow.FlowRunError):
        run_flow.validate_message(message)


def test_valid_message_is_trimmed():
    assert run_flow.validate_message("  hello  ") == "hello"


def test_extract_text_standard_shape():
    payload = {"outputs": [{"outputs": [{"results": {"message": {"text": "Two open requests."}}}]}]}
    assert run_flow.extract_text(payload) == "Two open requests."


def test_extract_text_fallback_and_missing():
    assert run_flow.extract_text({"data": [{"other": 1}, {"text": "fallback"}]}) == "fallback"
    with pytest.raises(run_flow.FlowRunError):
        run_flow.extract_text({"outputs": []})


def test_missing_config_names_the_variables(monkeypatch, tmp_path):
    monkeypatch.setattr(run_flow, "ROOT", tmp_path)
    for name in ("LANGFLOW_URL", "LANGFLOW_API_KEY", "FLOW_ID"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(run_flow.FlowRunError, match="LANGFLOW_API_KEY"):
        run_flow.load_config()
