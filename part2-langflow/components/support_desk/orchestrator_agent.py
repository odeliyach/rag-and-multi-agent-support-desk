"""Support Orchestrator: Langflow's Agent, with five changes.

1. Sub-agent text stays out. When sub-agents run as tools, their model output reaches the
   parent agent's event stream (Langflow 1.13.4), and the chat message became every
   sub-agent's text glued together, including internal findings. The Agent's Stream toggle
   is ignored. While one of this agent's tools is running, only tool events are passed on:
   the agent's own model never runs at the same time as its tools.
2. The Response Agent's text is the final answer. Asking the model to repeat it word for
   word was not reliable: after an email was sent, it replied "You're welcome!" and the
   confirmation was lost. `response_agent` is marked return-direct, so the run ends after
   it, and its text becomes the answer. This also saves one model call per turn.
3. No silent turns. The model sometimes returned neither text nor a tool call (observed
   with openai/gpt-oss-120b on Groq), and the chat showed an empty message. The call is
   repeated with a short reminder, and if it stays empty the user gets a clear message.
   Retries run at a higher temperature (0.7). A tool call that Groq rejects is a different
   case and is retried in the Groq component (groq_model.py), so it covers every agent.
4. Earlier turns are sent as text. With chat history as separate user and assistant messages,
   openai/gpt-oss-120b on Groq returned an empty reply or a broken tool call whenever the
   previous assistant reply was text only (for example a clarifying question). The earlier
   turns now go as one transcript inside the current user message; this turn's tool calls
   and results stay as normal messages. In tests it removed the failure, with no retry needed.
5. Guardrails on what goes in and out:
   - A message over 2,000 characters gets a clear reply without a model call.
   - If the run fails (for example a rate limit or a timeout), the user gets a clear message
     instead of a raw error. An answer already written by the Response Agent is kept.
   - A narrow output filter drops lines that look internal (findings fields such as
     `data_status:`, an SQL query, a Python traceback) and logs them. It never blocks the
     whole answer. Live tokens are not streamed, so the user sees only the filtered text.

Tool calls stay visible in the Playground and Traces are not affected. Everything else is
inherited from the built-in Agent.
"""

from __future__ import annotations

import re

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from lfx.components.models_and_agents.agent import AgentComponent

FINAL_ANSWER_TOOL = "response_agent"
ANALYSIS_TOOL = "analysis_agent"
FINDINGS_HEADER = "Findings (from the Analysis Agent, passed on by the system):"
NO_ANSWER_TEXT = (
    "I could not prepare the answer. If you asked to send an email, check the Sent folder "
    "before trying again."
)
EMPTY_REPLY_TEXT = "I could not process that message. Please send it again or rephrase it."
EMPTY_REPLY_REMINDER = "Your last reply was empty. Call the tool you need, or answer the user in text."
MAX_EMPTY_RETRIES = 2
RETRY_TEMPERATURE = 0.7
HISTORY_HEADER = "Earlier in this conversation (for context only):"
CURRENT_MESSAGE_HEADER = "Current message:"
MAX_INPUT_CHARS = 2000  # same limit as scripts/run_flow.py
TOO_LONG_TEXT = (
    f"Your message is longer than {MAX_INPUT_CHARS} characters. Please shorten it or split it "
    "into several messages."
)
MODEL_ERROR_TEXT = (
    "I could not finish this request because of a problem with the language model service (for "
    "example a rate limit, a timeout or an invalid reply). Please try again in a minute. If you "
    "asked to send an email, check the Sent folder before trying again."
)
_TOOL_EVENTS = ("on_tool_start", "on_tool_end", "on_tool_error")
_INTERNAL_LINE_PATTERNS = (
    re.compile(r"^\W*(data_status|records|record_count|missing_info)\W*\s*:", re.IGNORECASE),  # findings fields
    re.compile(r"\bSELECT\b.+\bFROM\s+\w"),  # an SQL query (upper case, as the agents write it)
    re.compile(r"Traceback \(most recent call last\)"),
)


def _text_of(output) -> str:
    content = getattr(output, "content", output)
    if isinstance(content, list):
        content = "".join(
            part if isinstance(part, str) else str(part.get("text", "")) for part in content
        )
    return content.strip() if isinstance(content, str) else ""


def _is_empty_reply(message) -> bool:
    return not _text_of(message) and not getattr(message, "tool_calls", None)


class HistoryAsText(AgentMiddleware):
    """Sends earlier turns as one text block inside the current user message."""

    async def awrap_model_call(self, request, handler):
        return await handler(request.override(messages=history_as_text(request.messages)))


def history_as_text(messages: list) -> list:
    """Earlier turns become a transcript in front of the latest user message.

    Messages after the latest user message (this turn's tool calls and results) stay as they are.
    """
    last_user = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
    earlier = []
    for message in messages[:last_user]:
        text = _text_of(message)
        if isinstance(message, HumanMessage) and text:
            earlier.append(f"User: {text}")
        elif isinstance(message, AIMessage) and text:
            earlier.append(f"Assistant: {text}")
    if not earlier:
        return messages
    current = HumanMessage(
        content=f"{HISTORY_HEADER}\n" + "\n".join(earlier)
        + f"\n\n{CURRENT_MESSAGE_HEADER}\n{_text_of(messages[last_user])}"
    )
    return [current, *messages[last_user + 1 :]]


class RetryEmptyReply(AgentMiddleware):
    """Repeats a model call that returned neither text nor a tool call.

    A tool call that Groq rejects is retried in the Groq component, for every agent.
    """

    async def awrap_model_call(self, request, handler):
        reminder = SystemMessage(content=EMPTY_REPLY_REMINDER)
        # A higher temperature on the retry: at 0.1 the model tends to repeat the same output.
        settings = {**(request.model_settings or {}), "temperature": RETRY_TEMPERATURE}
        retry = request.override(messages=[*request.messages, reminder], model_settings=settings)
        response = await handler(request)
        for _ in range(MAX_EMPTY_RETRIES):
            if not all(_is_empty_reply(m) for m in response.result):
                break
            response = await handler(retry)
        return response


def _final_event(text: str) -> dict:
    return {
        "event": "on_chat_model_end",
        "name": FINAL_ANSWER_TOOL,
        "run_id": "final-answer",
        "data": {"output": AIMessage(content=text)},
    }


def filter_answer(text: str) -> tuple[str, list[str]]:
    """Drop lines that look like internal data (findings fields, SQL, tracebacks).

    Returns (clean_text, removed_lines). Only matching lines are removed, never the whole answer.
    """
    kept, removed = [], []
    for line in text.splitlines():
        (removed if any(p.search(line) for p in _INTERNAL_LINE_PATTERNS) else kept).append(line)
    return "\n".join(kept).strip(), removed


def _swap_messages(value, replaced: dict):
    """Return value with replaced messages swapped in (lists and dicts are copied, not changed)."""
    if isinstance(value, AIMessage):
        return replaced.get(value.id) or replaced.get(id(value)) or value
    if isinstance(value, list):
        return [_swap_messages(item, replaced) for item in value]
    if isinstance(value, dict):
        return {key: _swap_messages(item, replaced) for key, item in value.items()}
    return value


class ChatEvents:
    """Wraps an agent graph and shapes its event stream into the chat answer."""

    def __init__(self, graph, log=None, preset_answer: str | None = None):
        self._graph = graph
        self._log = log or (lambda message: None)
        self._preset_answer = preset_answer
        self._replaced: dict = {}  # original message (by id) -> filtered copy

    def __getattr__(self, name):
        return getattr(self._graph, name)

    async def astream_events(self, *args, **kwargs):
        if self._preset_answer is not None:  # answered without running the agent
            yield _final_event(self._preset_answer)
            return
        running_tools: set[str] = set()
        final_answer = None  # set when the final-answer tool ran and the model has not run since
        silent = False  # True when the latest model reply had neither text nor a tool call
        try:
            async for event in self._graph.astream_events(*args, **kwargs):
                kind = event["event"]
                if kind == "on_tool_start":
                    running_tools.add(event["run_id"])
                elif kind in ("on_tool_end", "on_tool_error"):
                    running_tools.discard(event["run_id"])
                    if not running_tools and event.get("name") == FINAL_ANSWER_TOOL:
                        output = event.get("data", {}).get("output")
                        failed = kind == "on_tool_error" or getattr(output, "status", "") == "error"
                        final_answer = NO_ANSWER_TEXT if failed else _text_of(output) or NO_ANSWER_TEXT
                elif kind == "on_chat_model_start" and not running_tools:
                    final_answer = None  # the model continues, so it writes the answer itself
                elif kind == "on_chat_model_end" and not running_tools:
                    output = event.get("data", {}).get("output")
                    silent = _is_empty_reply(output)
                    event = self._filtered(event, output)
                elif kind == "on_chat_model_stream":
                    continue  # no live tokens: the user sees only the filtered answer
                elif kind in ("on_chain_stream", "on_chain_end"):
                    event = self._swap_in_state(event)
                if kind in _TOOL_EVENTS or not running_tools:
                    yield event
        except Exception as exc:  # noqa: BLE001 - the user gets a clear message, not a raw error
            self._log(f"Agent run failed: {type(exc).__name__}: {str(exc)[:300]}")
            if final_answer is None:
                final_answer = MODEL_ERROR_TEXT
        if final_answer is None and silent:
            final_answer = EMPTY_REPLY_TEXT
        if final_answer is not None:
            clean, removed = filter_answer(final_answer)
            self._report(removed)
            yield _final_event(clean or NO_ANSWER_TEXT)

    def _filtered(self, event: dict, output) -> dict:
        text = _text_of(output)
        if not text or getattr(output, "tool_calls", None):
            return event
        clean, removed = filter_answer(text)
        if not removed:
            return event
        self._report(removed)
        # Same id, so Langflow treats it as the same message and does not add the raw text back.
        message = output.model_copy(update={"content": clean or NO_ANSWER_TEXT})
        self._replaced[id(output)] = message
        if output.id:
            self._replaced[output.id] = message
        return {**event, "data": {**event.get("data", {}), "output": message}}

    def _swap_in_state(self, event: dict) -> dict:
        """Put filtered messages into the graph state events that Langflow reads the answer from."""
        if not self._replaced:
            return event
        data = event.get("data") or {}
        changed = {key: _swap_messages(data[key], self._replaced) for key in ("output", "chunk") if key in data}
        return {**event, "data": {**data, **changed}} if changed else event

    def _report(self, removed: list[str]) -> None:
        if removed:
            self._log(f"Output filter removed {len(removed)} line(s): {' | '.join(removed)[:500]}")


def _result_text(result) -> str:
    if isinstance(result, str):
        return result.strip()
    text = getattr(result, "text", None)
    return text.strip() if isinstance(text, str) else _text_of(result)


class FindingsRelay:
    """Passes the Analysis Agent's findings to the Response Agent in code, for one run.

    The model used to copy the whole findings block into the response_agent call. Long,
    multi-line copies were where it broke the tool-call format (P30), they cost tokens, and
    the model could change the facts while copying. Now the model writes only the brief, and
    the latest findings are appended to it here, unchanged.
    """

    def __init__(self, log=None):
        self._findings = ""
        self._log = log or (lambda message: None)

    def attach(self, tool) -> None:
        original = getattr(tool, "_support_original_coroutine", None) or tool.coroutine
        if original is None or tool.name not in (ANALYSIS_TOOL, FINAL_ANSWER_TOOL):
            return
        object.__setattr__(tool, "_support_original_coroutine", original)
        tool.coroutine = self._wrap(tool.name, original)

    def _wrap(self, name, original):
        async def run(*args, **kwargs):
            if name == FINAL_ANSWER_TOOL and self._findings:
                kwargs["input_value"] = self.with_findings(kwargs.get("input_value", ""))
                self._log("Findings passed to response_agent by code.")
            result = await original(*args, **kwargs)
            if name == ANALYSIS_TOOL:
                self._findings = _result_text(result) or self._findings
            return result

        return run

    def with_findings(self, brief: str) -> str:
        return f"{(brief or '').rstrip()}\n\n{FINDINGS_HEADER}\n{self._findings}"


class SupportOrchestratorComponent(AgentComponent):
    display_name = "Support Orchestrator"
    description = (
        "Entry point of the support desk assistant. Understands each message, decides which "
        "specialist is needed and passes it the context. The Response Agent's text is the answer."
    )
    name = "SupportOrchestrator"

    def create_agent_runnable(self, **kwargs):
        relay = FindingsRelay(log=self.log)
        for tool in self.tools or []:
            if tool.name == FINAL_ANSWER_TOOL:
                tool.return_direct = True
            relay.attach(tool)
        return super().create_agent_runnable(**kwargs)

    def _build_middleware(self, llm, **kwargs):
        # Order matters: the retry wraps the call that already carries the history as text.
        return [*super()._build_middleware(llm, **kwargs), RetryEmptyReply(), HistoryAsText()]

    async def run_agent(self, agent):
        text = _text_of(self.input_value) if self.input_value else ""
        preset = TOO_LONG_TEXT if len(text) > MAX_INPUT_CHARS else None
        if preset:
            self.log(f"Message rejected: {len(text)} characters (limit {MAX_INPUT_CHARS}).")
        return await super().run_agent(ChatEvents(agent, log=self.log, preset_answer=preset))
