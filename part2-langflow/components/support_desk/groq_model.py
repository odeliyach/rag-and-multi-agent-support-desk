"""Groq (native): a Langflow model component that uses the langchain-groq client.

Langflow 1.13 has no Groq component. This one uses the provider's own client and adds:

1. A timeout and a retry limit (the client waits as Groq asks after a rate limit).
2. Safe deep copies (see ShareableChatGroq), needed when an agent runs as a tool.
3. No streaming. With streaming, Groq's error for a tool call it could not read arrives
   without its error code and without the model's output, and in a small test the failure
   was more frequent (first attempts: 0 of 4 worked with streaming, 2 of 3 without).
4. A new attempt when Groq rejects the model's tool call (`tool_use_failed`). openai/gpt-oss
   sometimes writes a tool call Groq cannot read: a format token leaks into the tool name
   ("response_agent<|channel|>commentary") or the JSON is broken. The rejected output
   (`failed_generation`) also had garbled arguments, so it is not repaired and reused: the
   model is asked again, at a higher temperature so it does not repeat the same output.
   This covers every agent that uses this model. Other errors are raised as before.

The API key comes from the GROQ_API_KEY global variable (Credential).
"""

from __future__ import annotations

from langchain_groq import ChatGroq
from lfx.base.models.model import LCModelComponent
from lfx.field_typing import LanguageModel
from lfx.field_typing.range_spec import RangeSpec
from lfx.inputs.inputs import DropdownInput, IntInput, SecretStrInput, SliderInput

TOOL_CALL_RETRIES = 3
RETRY_TEMPERATURE = 0.7


def is_rejected_tool_call(exc: Exception) -> bool:
    """True for Groq's 400 error for a tool call it could not read."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error", body)
        if isinstance(error, dict) and error.get("code") == "tool_use_failed":
            return True
    return "tool_use_failed" in str(exc)


class ShareableChatGroq(ChatGroq):
    """ChatGroq that can be deep-copied and asks again when Groq rejects a tool call.

    Langflow deep-copies an agent (with its model) when the agent runs as a tool. ChatGroq
    holds an HTTP client that cannot be copied ("cannot pickle SyncHttpxClientWrapper").
    The client keeps no conversation state, so a copy can safely share it.
    """

    def __deepcopy__(self, memo=None):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        for attempt in range(TOOL_CALL_RETRIES + 1):
            try:
                return super()._generate(messages, stop, run_manager, **_attempt_kwargs(kwargs, attempt))
            except Exception as exc:
                if attempt == TOOL_CALL_RETRIES or not is_rejected_tool_call(exc):
                    raise
                _log_retry(run_manager, attempt)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        for attempt in range(TOOL_CALL_RETRIES + 1):
            try:
                return await super()._agenerate(messages, stop, run_manager, **_attempt_kwargs(kwargs, attempt))
            except Exception as exc:
                if attempt == TOOL_CALL_RETRIES or not is_rejected_tool_call(exc):
                    raise
                _log_retry(run_manager, attempt)


def _attempt_kwargs(kwargs: dict, attempt: int) -> dict:
    return kwargs if attempt == 0 else {**kwargs, "temperature": RETRY_TEMPERATURE}


def _log_retry(run_manager, attempt: int) -> None:
    message = f"Groq rejected the tool call (tool_use_failed); new attempt {attempt + 1} of {TOOL_CALL_RETRIES}."
    if run_manager is not None and hasattr(run_manager, "on_text"):
        try:
            run_manager.on_text(message)
        except Exception:  # noqa: BLE001 - logging must never break the call
            pass


class GroqNativeModelComponent(LCModelComponent):
    display_name = "Groq (native)"
    description = "Generate text with Groq models through the native langchain-groq client."
    icon = "Groq"
    name = "GroqNativeModel"

    inputs = [
        *LCModelComponent.get_base_inputs(),
        DropdownInput(
            name="model_name",
            display_name="Model",
            options=["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
            value="openai/gpt-oss-120b",
            combobox=True,
        ),
        SecretStrInput(
            name="api_key",
            display_name="Groq API Key",
            info="Use the GROQ_API_KEY global variable.",
            required=True,
        ),
        SliderInput(
            name="temperature",
            display_name="Temperature",
            value=0.1,
            range_spec=RangeSpec(min=0, max=1, step=0.01),
        ),
        IntInput(
            name="max_retries",
            display_name="Max Retries",
            value=5,
            advanced=True,
            info="Free tier: 8,000 tokens per minute. The client waits as Groq asks before each retry.",
        ),
        IntInput(name="timeout", display_name="Timeout (seconds)", value=60, advanced=True),
    ]

    def build_model(self) -> LanguageModel:  # type: ignore[type-var]
        return ShareableChatGroq(
            model=self.model_name,
            api_key=self.api_key,
            temperature=self.temperature,
            max_retries=self.max_retries,
            timeout=self.timeout,
            disable_streaming=True,
        )
