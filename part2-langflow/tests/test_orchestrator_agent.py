"""Offline tests for the Support Orchestrator: real agent graphs with scripted fake models."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("lfx", reason="Langflow (lfx) is not installed; run these tests in the Langflow environment")

from langchain.agents import create_agent  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult  # noqa: E402
from langchain_core.tools import StructuredTool, tool  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "orchestrator_agent",
    Path(__file__).resolve().parent.parent / "components" / "support_desk" / "orchestrator_agent.py",
)
orchestrator = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = orchestrator  # a Langflow Component looks up its own module
_spec.loader.exec_module(orchestrator)


class ScriptedModel(BaseChatModel):
    """Replies with the scripted messages in order, streaming each one as a single chunk."""

    replies: list

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self.replies.pop(0))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        reply = self.replies.pop(0)
        calls = [
            {"name": c["name"], "args": json.dumps(c["args"]), "id": c["id"], "index": i}
            for i, c in enumerate(reply.tool_calls)
        ]
        chunk = ChatGenerationChunk(message=AIMessageChunk(content=reply.content, tool_call_chunks=calls))
        if run_manager and reply.content:
            run_manager.on_llm_new_token(reply.content, chunk=chunk)
        yield chunk


def scripted(*messages):
    return ScriptedModel(replies=list(messages))


def build_parent_agent():
    """A parent agent whose tool is itself an agent, like the Orchestrator and a sub-agent."""
    child = create_agent(scripted(AIMessage(content="INTERNAL findings")), tools=[])

    @tool
    async def analysis_agent(input_value: str) -> str:
        """Analyse a request."""
        result = await child.ainvoke({"messages": [("user", input_value)]})
        return result["messages"][-1].content

    call = {"name": "analysis_agent", "args": {"input_value": "brief"}, "id": "call-1"}
    model = scripted(AIMessage(content="", tool_calls=[call]), AIMessage(content="FINAL answer"))
    return create_agent(model, tools=[analysis_agent])


async def collect(graph):
    stream = graph.astream_events({"messages": [("user", "hi")]}, version="v2")
    return [event async for event in stream]


def model_texts(events):
    return [e["data"]["output"].content for e in events if e["event"] == "on_chat_model_end"]


def test_unwrapped_agent_leaks_sub_agent_text():
    """Documents the behaviour the component exists to fix."""
    events = asyncio.run(collect(build_parent_agent()))
    assert "INTERNAL findings" in model_texts(events)


def test_wrapped_agent_keeps_only_its_own_text():
    events = asyncio.run(collect(orchestrator.ChatEvents(build_parent_agent())))
    assert model_texts(events) == ["", "FINAL answer"]
    assert not [e for e in events if e["event"] == "on_chat_model_stream"]  # only the filtered answer is shown


def test_tool_calls_stay_visible():
    events = asyncio.run(collect(orchestrator.ChatEvents(build_parent_agent())))
    tool_events = [(e["event"], e["name"]) for e in events if e["event"].startswith("on_tool")]
    assert tool_events == [("on_tool_start", "analysis_agent"), ("on_tool_end", "analysis_agent")]


def test_chat_message_built_by_langflow_contains_only_the_final_answer():
    """Runs the component's real run_agent, so Langflow's own event handling builds the message."""
    component = orchestrator.SupportOrchestratorComponent()
    component.set(input_value="hi")

    async def keep_message(message, *args, **kwargs):
        return message

    component.send_message = keep_message
    result = asyncio.run(component.run_agent(build_parent_agent()))
    assert result.text == "FINAL answer"


def run_component(model, *tools):
    """Builds the agent and runs it through the component's own methods."""
    component = orchestrator.SupportOrchestratorComponent()
    component.set(input_value="hi", system_prompt="Route the request.", max_iterations=5)
    component.tools = list(tools)
    component._get_llm = lambda: model

    async def keep_message(message, *args, **kwargs):
        return message

    component.send_message = keep_message
    return asyncio.run(component.run_agent(component.create_agent_runnable()))


def sub_agent_tool(name, reply):
    """A tool that runs its own agent, as a sub-agent does."""
    child = create_agent(scripted(AIMessage(content=reply)), tools=[])

    async def run(input_value: str) -> str:
        result = await child.ainvoke({"messages": [("user", input_value)]})
        return result["messages"][-1].content

    return StructuredTool.from_function(coroutine=run, name=name, description=name)


def call(name, call_id):
    return {"name": name, "args": {"input_value": "brief"}, "id": call_id}


def test_response_agent_text_is_the_answer_without_another_model_call():
    model = scripted(
        AIMessage(content="", tool_calls=[call("analysis_agent", "1")]),
        AIMessage(content="", tool_calls=[call("response_agent", "2")]),
        AIMessage(content="You're welcome!"),
    )
    result = run_component(
        model,
        sub_agent_tool("analysis_agent", "INTERNAL findings"),
        sub_agent_tool("response_agent", "Email sent to john@example.com."),
    )
    assert result.text == "Email sent to john@example.com."
    assert [reply.content for reply in model.replies] == ["You're welcome!"]  # never requested


def test_empty_response_agent_answer_gets_a_clear_message():
    model = scripted(AIMessage(content="", tool_calls=[call("response_agent", "1")]))
    result = run_component(model, sub_agent_tool("response_agent", " "))
    assert result.text == orchestrator.NO_ANSWER_TEXT


def test_model_keeps_the_answer_when_it_runs_again_after_response_agent():
    """Both tools requested at once: the run continues, so only the model's answer is shown."""
    model = scripted(
        AIMessage(content="", tool_calls=[call("analysis_agent", "1"), call("response_agent", "2")]),
        AIMessage(content="FINAL answer"),
    )
    result = run_component(
        model,
        sub_agent_tool("analysis_agent", "INTERNAL findings"),
        sub_agent_tool("response_agent", "early answer"),
    )
    assert result.text == "FINAL answer"


def test_empty_model_reply_is_retried():
    model = scripted(
        AIMessage(content=""),
        AIMessage(content="", tool_calls=[call("response_agent", "1")]),
    )
    result = run_component(model, sub_agent_tool("response_agent", "Two open requests."))
    assert result.text == "Two open requests."
    assert model.replies == []


def test_earlier_turns_become_one_text_message():
    messages = [
        HumanMessage(content="Send an update email."),
        AIMessage(content="Which customer should I send the update to?"),
        HumanMessage(content="Which open high-priority requests do we have?"),
        AIMessage(content="", tool_calls=[call("analysis_agent", "1")]),
        ToolMessage(content="findings", tool_call_id="1"),
    ]
    result = orchestrator.history_as_text(messages)
    assert len(result) == 3 and result[1:] == messages[3:]  # this turn's tool steps are kept
    assert result[0].content == (
        f"{orchestrator.HISTORY_HEADER}\n"
        "User: Send an update email.\n"
        "Assistant: Which customer should I send the update to?\n\n"
        f"{orchestrator.CURRENT_MESSAGE_HEADER}\n"
        "Which open high-priority requests do we have?"
    )


def test_first_message_is_sent_unchanged():
    messages = [HumanMessage(content="Hi")]
    assert orchestrator.history_as_text(messages) == messages


def test_model_receives_history_as_text():
    seen = []

    class RecordingModel(ScriptedModel):
        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            seen.append(messages)
            return super()._stream(messages, stop, run_manager, **kwargs)

    model = RecordingModel(replies=[AIMessage(content="", tool_calls=[call("response_agent", "1")])])
    component = orchestrator.SupportOrchestratorComponent()
    component.set(input_value="Which open requests?", system_prompt="Route the request.", max_iterations=5)
    component.tools = [sub_agent_tool("response_agent", "Two open requests.")]
    component._get_llm = lambda: model
    agent = component.create_agent_runnable()
    history = [HumanMessage(content="Send an update email."), AIMessage(content="To whom?")]
    stream = agent.astream_events(
        {"messages": [*history, HumanMessage(content="Which open requests?")]}, version="v2"
    )

    async def drain():
        async for _ in stream:
            pass

    asyncio.run(drain())
    non_system = [m for m in seen[0] if m.type != "system"]
    assert len(non_system) == 1
    assert "User: Send an update email." in non_system[0].content


def test_empty_reply_retry_uses_a_higher_temperature():
    class RecordingModel(ScriptedModel):
        bound: list = []

        def bind_tools(self, tools, **kwargs):
            self.bound.append(kwargs)
            return self

    model = RecordingModel(
        replies=[AIMessage(content=""), AIMessage(content="", tool_calls=[call("response_agent", "1")])], bound=[]
    )
    result = run_component(model, sub_agent_tool("response_agent", "Two open requests."))
    assert result.text == "Two open requests."
    first_call, retry = model.bound[-2], model.bound[-1]  # earlier entries come from building the agent
    assert "temperature" not in first_call  # the node's own setting
    assert retry["temperature"] == orchestrator.RETRY_TEMPERATURE


def test_rejected_tool_call_is_not_retried_here():
    """The Groq component retries it (for every agent), so the Orchestrator must not add more calls."""
    class RejectingModel(ScriptedModel):
        calls: int = 0

        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            self.calls += 1
            raise ValueError("Error code: 400 - {'error': {'code': 'tool_use_failed'}}")

    model = RejectingModel(replies=[])
    result = run_component(model, sub_agent_tool("response_agent", "unused"))
    assert result.text == orchestrator.MODEL_ERROR_TEXT
    assert model.calls == 1


class CountingBrokenModel(ScriptedModel):
    calls: int = 0

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        raise ValueError("Error code: 429 - rate_limit_exceeded")


def test_other_model_errors_are_not_retried_and_give_a_clear_message():
    model = CountingBrokenModel(replies=[])
    result = run_component(model, sub_agent_tool("response_agent", "unused"))
    assert result.text == orchestrator.MODEL_ERROR_TEXT
    assert "429" not in result.text
    assert model.calls == 1


def test_answer_already_written_survives_a_later_error():
    events = [
        {"event": "on_tool_start", "name": "response_agent", "run_id": "t1", "data": {}},
        {"event": "on_tool_end", "name": "response_agent", "run_id": "t1",
         "data": {"output": AIMessage(content="Email sent to john@example.com.")}},
    ]

    class FailingGraph:
        async def astream_events(self, *args, **kwargs):
            for event in events:
                yield event
            raise RuntimeError("stream broke")

    out = asyncio.run(_collect_wrapped(orchestrator.ChatEvents(FailingGraph())))
    assert model_texts(out) == ["Email sent to john@example.com."]


async def _collect_wrapped(wrapped):
    return [event async for event in wrapped.astream_events({}, version="v2")]


def test_too_long_message_is_answered_without_a_model_call():
    model = scripted()  # no replies: any model call would fail
    component = orchestrator.SupportOrchestratorComponent()
    component.set(input_value="x" * (orchestrator.MAX_INPUT_CHARS + 1), system_prompt="Route.", max_iterations=5)
    component.tools = [sub_agent_tool("response_agent", "unused")]
    component._get_llm = lambda: model

    async def keep_message(message, *args, **kwargs):
        return message

    component.send_message = keep_message
    result = asyncio.run(component.run_agent(component.create_agent_runnable()))
    assert result.text == orchestrator.TOO_LONG_TEXT


def test_message_at_the_limit_is_processed():
    component = orchestrator.SupportOrchestratorComponent()
    component.set(input_value="x" * orchestrator.MAX_INPUT_CHARS, system_prompt="Route.", max_iterations=5)
    component.tools = [sub_agent_tool("response_agent", "Done.")]
    component._get_llm = lambda: scripted(AIMessage(content="", tool_calls=[call("response_agent", "1")]))

    async def keep_message(message, *args, **kwargs):
        return message

    component.send_message = keep_message
    assert asyncio.run(component.run_agent(component.create_agent_runnable())).text == "Done."


@pytest.mark.parametrize("line", [
    "data_status: found",
    "**records:** 1 | John Smith | john@example.com",
    "- missing_info: invoice number",
    "record_count: 2",
    "SELECT id, email FROM support_requests WHERE priority = 'High' LIMIT 20",
    "Traceback (most recent call last):",
])
def test_filter_removes_internal_lines(line):
    clean, removed = orchestrator.filter_answer(f"Two open requests.\n{line}\nNext step: reply?")
    assert clean == "Two open requests.\nNext step: reply?"
    assert removed == [line]


@pytest.mark.parametrize("text", [
    "Please select the customer from the list above.",
    "Records show two open requests.",
    "Missing information: the invoice number.",
    "| John Smith | john@example.com | Login Issue | High | Open |",
])
def test_filter_keeps_normal_answer_lines(text):
    assert orchestrator.filter_answer(text) == (text, [])


def test_filter_applies_to_the_response_agent_answer():
    model = scripted(AIMessage(content="", tool_calls=[call("response_agent", "1")]))
    answer = "Two open requests.\ndata_status: found\nNext step: reply?"
    result = run_component(model, sub_agent_tool("response_agent", answer))
    assert result.text == "Two open requests.\nNext step: reply?"


def test_filter_applies_to_the_orchestrators_own_answer():
    model = scripted(AIMessage(content="Hello!\nSELECT name FROM support_requests"))
    result = run_component(model, sub_agent_tool("response_agent", "unused"))
    assert result.text == "Hello!"
    assert "SELECT" not in str(result.data) and "SELECT" not in str(result.content_blocks)


def test_answer_made_only_of_internal_lines_gets_a_clear_message():
    model = scripted(AIMessage(content="", tool_calls=[call("response_agent", "1")]))
    result = run_component(model, sub_agent_tool("response_agent", "data_status: error"))
    assert result.text == orchestrator.NO_ANSWER_TEXT


def test_model_that_stays_empty_gives_a_clear_message():
    model = scripted(*[AIMessage(content="") for _ in range(orchestrator.MAX_EMPTY_RETRIES + 1)])
    result = run_component(model, sub_agent_tool("response_agent", "unused"))
    assert result.text == orchestrator.EMPTY_REPLY_TEXT
    assert model.replies == []  # the first call and every retry were made


def echo_tool(name):
    """A tool that returns the brief it received, to see what reached it."""
    async def run(input_value: str) -> str:
        return f"RECEIVED: {input_value}"

    return StructuredTool.from_function(coroutine=run, name=name, description=name)


def test_findings_are_passed_to_the_response_agent_by_code():
    model = scripted(
        AIMessage(content="", tool_calls=[call("analysis_agent", "1")]),
        AIMessage(content="", tool_calls=[call("response_agent", "2")]),
    )
    findings = "data_status: found\nrecords:\n1 | John Smith | john@example.com | Login Issue | High | Open"
    result = run_component(model, sub_agent_tool("analysis_agent", findings), echo_tool("response_agent"))
    # The output filter would drop "data_status:" and "records:" lines; the record line itself stays.
    assert orchestrator.FINDINGS_HEADER in result.text
    assert "1 | John Smith | john@example.com | Login Issue | High | Open" in result.text


def test_relay_appends_the_latest_findings_unchanged():
    relay = orchestrator.FindingsRelay()
    analysis, response = echo_tool("analysis_agent"), echo_tool("response_agent")
    relay.attach(analysis)
    relay.attach(response)
    asyncio.run(analysis.coroutine(input_value="first"))
    asyncio.run(analysis.coroutine(input_value="second"))
    out = asyncio.run(response.coroutine(input_value="Task: answer\nSend email: no"))
    assert out == f"RECEIVED: Task: answer\nSend email: no\n\n{orchestrator.FINDINGS_HEADER}\nRECEIVED: second"


def test_relay_adds_nothing_without_findings():
    relay = orchestrator.FindingsRelay()
    response = echo_tool("response_agent")
    relay.attach(response)
    assert asyncio.run(response.coroutine(input_value="Task: write a template")) == "RECEIVED: Task: write a template"


def test_relay_does_not_stack_wrappers_across_runs():
    tool = echo_tool("response_agent")
    first = orchestrator.FindingsRelay()
    first.attach(tool)
    first._findings = "old findings"
    orchestrator.FindingsRelay().attach(tool)  # the next run gets a fresh relay
    assert asyncio.run(tool.coroutine(input_value="brief")) == "RECEIVED: brief"


def test_relay_leaves_other_tools_alone():
    tool = echo_tool("support_sql_query_component")
    original = tool.coroutine
    orchestrator.FindingsRelay().attach(tool)
    assert tool.coroutine is original
