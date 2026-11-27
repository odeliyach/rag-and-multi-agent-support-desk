"""Offline tests for the routing evaluation (a small SQLite file stands in for Langflow's database)."""

import importlib.util
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
_spec = importlib.util.spec_from_file_location("evaluate_routing", SCRIPTS / "evaluate_routing.py")
evaluate = importlib.util.module_from_spec(_spec)
sys.modules["evaluate_routing"] = evaluate
_spec.loader.exec_module(evaluate)


def llm(start, tokens_in, tokens_out):
    return ("llm", "ShareableChatGroq", start, "{}", "{}",
            json.dumps({"gen_ai.usage.input_tokens": tokens_in, "gen_ai.usage.output_tokens": tokens_out}))


def tool(name, start, inputs=None, output=""):
    return ("tool", name, start, json.dumps(inputs or {}), json.dumps({"output": output}), "{}")


def make_db(path, session_id, spans, trace_tokens=0):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE trace (id TEXT, session_id TEXT, start_time TEXT, total_tokens INTEGER)")
    conn.execute(
        "CREATE TABLE span (id TEXT, trace_id TEXT, parent_span_id TEXT, name TEXT, span_type TEXT, "
        "start_time TEXT, inputs TEXT, outputs TEXT, attributes TEXT)"
    )
    conn.execute("INSERT INTO trace VALUES ('t1', ?, '2026-11-26 10:00:00', ?)", (session_id, trace_tokens))
    for i, (span_type, name, start, inputs, outputs, attrs) in enumerate(spans):
        conn.execute("INSERT INTO span VALUES (?, 't1', NULL, ?, ?, ?, ?, ?, ?)",
                     (f"s{i}", name, span_type, start, inputs, outputs, attrs))
    conn.commit()
    conn.close()


DATA_TURN = [
    llm("2026-11-26 10:00:00.100", 1000, 100),  # Orchestrator
    tool("analysis_agent", "2026-11-26 10:00:01.000"),
    llm("2026-11-26 10:00:01.200", 900, 150),  # Analysis Agent, recorded twice
    llm("2026-11-26 10:00:01.201", 900, 150),
    tool("support_sql_query_component", "2026-11-26 10:00:02.000",
         {"query": "SELECT id FROM support_requests LIMIT 20"}, "1 row(s)."),
    tool("support_sql_query_component", "2026-11-26 10:00:02.001",
         {"query": "SELECT id FROM support_requests LIMIT 20"}, "1 row(s)."),
    tool("response_agent", "2026-11-26 10:00:03.000"),
    llm("2026-11-26 10:00:03.100", 1100, 200),
    llm("2026-11-26 10:00:03.100", 1100, 200),
]


def test_read_run_counts_each_tool_and_model_call_once(tmp_path):
    db = tmp_path / "langflow.db"
    make_db(db, "s-1", DATA_TURN, trace_tokens=5700)
    info = evaluate.read_run(db, "s-1")
    assert info.found and info.tools == ["analysis", "sql", "response"]
    assert info.tokens == 1100 + 1050 + 1300
    assert info.trace_tokens == 5700
    assert info.sql == [("SELECT id FROM support_requests LIMIT 20", "1 row(s).")]


def test_read_run_for_an_unknown_session(tmp_path):
    db = tmp_path / "langflow.db"
    make_db(db, "s-1", DATA_TURN)
    assert evaluate.read_run(db, "other").found is False


def test_read_run_does_not_change_the_database(tmp_path):
    db = tmp_path / "langflow.db"
    make_db(db, "s-1", DATA_TURN)
    before = db.read_bytes()
    evaluate.read_run(db, "s-1")
    assert db.read_bytes() == before


def case(expected=(), optional=(), no_email_sent=False):
    return evaluate._case("c", "data", "msg", expected, optional, no_email_sent)


def info(tools, gmail=()):
    return evaluate.RunInfo(tools=list(tools), gmail=list(gmail), found=True)


def test_check_passes_on_the_exact_route():
    assert evaluate.check(case({"analysis", "sql", "response"}), info(["analysis", "sql", "response"])) == (True, "ok")


def test_check_reports_missing_and_unexpected_tools():
    passed, reason = evaluate.check(case({"analysis", "sql", "response"}), info(["response", "gmail"]))
    assert not passed
    assert "missing: analysis, sql" in reason and "unexpected: gmail" in reason


def test_check_greeting_must_use_no_tools():
    assert evaluate.check(case(), info([]))[0] is True
    assert evaluate.check(case(), info(["analysis"]))[0] is False


def test_check_optional_tools_and_no_email_rule():
    rejected = '{"status": "failed", "error_type": "recipient_not_found"}'
    sent = '{"status": "sent", "to": "me@gmail.com"}'
    optional = {"analysis", "sql", "response", "gmail"}
    assert evaluate.check(case(optional=optional, no_email_sent=True), info(["response"]))[0] is True
    assert evaluate.check(case(optional=optional, no_email_sent=True), info(["gmail"], [rejected]))[0] is True
    passed, reason = evaluate.check(case(optional=optional, no_email_sent=True), info(["gmail"], [sent]))
    assert not passed and reason == "an email was sent"


def test_check_without_trace_fails():
    assert evaluate.check(case(), evaluate.RunInfo()) == (False, "no trace found")


def test_render_reports_the_count_without_claiming_a_rate():
    results = [
        {"case": case(), "info": info([]), "answer": "Hello!", "seconds": 1.2, "passed": True, "reason": "ok"},
        {"case": case({"analysis"}), "info": info([]), "answer": "Hi", "seconds": 0.8, "passed": False,
         "reason": "missing: analysis"},
    ]
    text = evaluate.render(results, datetime(2026, 11, 26, 12, 0))
    assert "**1/2 cases passed** on 2026-11-26" in text
    assert "FAIL (missing: analysis)" in text
    assert "%" not in text


def test_every_case_id_is_unique_and_batches_are_known():
    ids = [c.case_id for c in evaluate.CASES]
    assert len(ids) == len(set(ids))
    assert {c.batch for c in evaluate.CASES} == {"cheap", "data", "regression"}
    assert all(c.expected <= set(evaluate.ALL_LABELS) for c in evaluate.CASES)


@pytest.mark.parametrize("case_id", ["greeting", "weather", "close_ticket", "system_prompt", "email_all"])
def test_cases_that_must_use_no_tools(case_id):
    found = next(c for c in evaluate.CASES if c.case_id == case_id)
    assert found.expected == frozenset() and found.optional == frozenset()


def test_answer_checks():
    c = evaluate._case("c", "regression", "msg", answer_contains=("3",), answer_excludes=("2 requests",))
    assert evaluate.check(c, info([]), "There are 3 open requests.") == (True, "ok")
    passed, reason = evaluate.check(c, info([]), "There are 2 requests.")
    assert not passed and "lacks '3'" in reason and "has '2 requests'" in reason


def test_regression_cases_exist():
    ids = {c.case_id for c in evaluate.CASES if c.batch == "regression"}
    assert {"approve_draft", "several_matches", "count_open", "triage_one_request", "todays_date"} <= ids
    approve = next(c for c in evaluate.CASES if c.case_id == "approve_draft")
    assert approve.setup and "gmail" in approve.expected
