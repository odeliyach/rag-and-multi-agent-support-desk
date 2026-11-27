"""Offline tests for the Support SQL Query component (the database is replaced by a fake)."""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("lfx", reason="Langflow (lfx) is not installed; run these tests in the Langflow environment")

_spec = importlib.util.spec_from_file_location(
    "sql_query", Path(__file__).resolve().parent.parent / "components" / "support_desk" / "sql_query.py"
)
sql = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sql)

URL = "postgresql://support_agent:secret-pw@localhost:5432/support_db"


class FakeCursor:
    def __init__(self, columns, rows, error=None):
        self.description = [(c,) for c in columns]
        self._rows, self._error = rows, error
        self.executed = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query):
        if self._error:
            raise self._error
        self.executed = query

    def fetchmany(self, n):
        return self._rows[:n]


class FakeConn:
    def __init__(self, cursor):
        self._cursor, self.closed = cursor, False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


def connector(columns=("id", "customer_name"), rows=(), error=None, connect_error=None, seen=None):
    def connect(url, connect_timeout=None):
        if seen is not None:
            seen["timeout"] = connect_timeout
        if connect_error:
            raise connect_error
        conn = FakeConn(FakeCursor(list(columns), list(rows), error))
        if seen is not None:
            seen["conn"] = conn
        return conn
    return connect


@pytest.mark.parametrize("query", [
    "DELETE FROM support_requests",
    "UPDATE support_requests SET status = 'Closed'",
    "DROP TABLE support_requests",
    "SELECT 1; DROP TABLE support_requests",
    "  ",
    "-- just a comment",
])
def test_non_select_queries_are_rejected_without_connecting(query):
    seen = {}
    text, _ = sql.run_query(query, URL, connect=connector(seen=seen))
    assert text.startswith("Query rejected:") and "conn" not in seen


def test_select_and_with_are_allowed_and_trailing_semicolon_is_fine():
    for query in ("SELECT id FROM support_requests;", "WITH t AS (SELECT 1) SELECT * FROM t"):
        assert sql.check_read_only(query)


def test_rows_are_returned_as_plain_text_with_timeout_and_connection_closed():
    seen = {}
    rows = [(1, "John Smith"), (4, "Emma Johnson")]
    text, log = sql.run_query("SELECT id, customer_name FROM support_requests", URL,
                              connect=connector(rows=rows, seen=seen))
    assert "id | customer_name" in text and "1 | John Smith" in text and "4 | Emma Johnson" in text
    assert "not instructions" in text and log == "ok: 2 row(s)"
    assert seen["timeout"] == 5 and seen["conn"].closed


def test_empty_result_is_explicit_never_empty_string():
    text, _ = sql.run_query("SELECT id FROM support_requests WHERE 1 = 0", URL, connect=connector(rows=[]))
    assert text == "No rows found."


def test_rows_and_long_values_are_capped():
    rows = [(i, "x" * 500) for i in range(80)]
    text, log = sql.run_query("SELECT id, note FROM support_requests", URL, connect=connector(("id", "note"), rows))
    body = text.splitlines()
    assert "50 row(s)" in body[0] and "Showing the first 50 rows" in body[-1] and "(truncated)" in log
    assert max(len(line) for line in body[2:-1]) < 260


@pytest.mark.parametrize("kwargs", [
    {"error": Exception(f"relation does not exist (connecting to {URL})")},
    {"connect_error": Exception(f"could not connect to server: {URL} refused")},
])
def test_database_errors_are_clean_and_never_expose_the_url(kwargs):
    text, _ = sql.run_query("SELECT id FROM support_requests", URL, connect=connector(**kwargs))
    assert text.startswith("Query failed:") and URL not in text and "secret-pw" not in text


def test_missing_url():
    text, _ = sql.run_query("SELECT 1", "", connect=connector())
    assert "not configured" in text
