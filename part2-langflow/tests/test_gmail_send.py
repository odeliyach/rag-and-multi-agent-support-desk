"""Offline tests for the Gmail Send component (SMTP is replaced by a fake)."""

import importlib.util
import smtplib
import socket
from pathlib import Path

import pytest

pytest.importorskip("lfx", reason="Langflow (lfx) is not installed; run these tests in the Langflow environment")

_spec = importlib.util.spec_from_file_location(
    "gmail_send", Path(__file__).resolve().parent.parent / "components" / "support_desk" / "gmail_send.py"
)
gmail = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gmail)

SENDER, PASSWORD = "desk@gmail.com", "app-password-1234"


class FakeSMTP:
    """Records calls; raises `error` on login or send when configured."""

    instances = []

    def __init__(self, host, port, timeout=None, error=None, fail_at="send"):
        self.host, self.port, self.timeout = host, port, timeout
        self.error, self.fail_at = error, fail_at
        self.started_tls = self.logged_in = False
        self.sent = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.started_tls = True

    def login(self, user, password):
        if self.error and self.fail_at == "login":
            raise self.error
        self.logged_in = True

    def send_message(self, message):
        if self.error and self.fail_at == "send":
            raise self.error
        self.sent.append(message)


def factory(error=None, fail_at="send"):
    return lambda host, port, timeout=None: FakeSMTP(host, port, timeout, error, fail_at)


CUSTOMERS = [
    ("John Smith", "john@example.com"),
    ("Sarah Cohen", "sarah@example.com"),
    ("Emma Johnson", "emma@example.com"),
]


class FakeConnection:
    def __init__(self, rows):
        self.rows, self.closed, self.queries = rows, False, []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query):
        self.queries.append(query)

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


def fake_db(rows=CUSTOMERS, error=None):
    def connect(url, connect_timeout=None):
        if error:
            raise error
        return FakeConnection(rows)

    return connect


def send(to="john@example.com", subject="Update on your request", body="Hello John", **kwargs):
    params = {
        "sender": SENDER,
        "app_password": PASSWORD,
        "smtp_factory": factory(),
        "database_url": "postgresql://agent:secret@localhost/db",
        "connect": fake_db(),
    }
    params.update(kwargs)
    return gmail.send_email(to, subject, body, **params)


def test_successful_send_uses_tls_login_and_timeout():
    FakeSMTP.instances.clear()
    result = send()
    smtp = FakeSMTP.instances[-1]
    assert result["status"] == "sent" and result["to"] == "john@example.com"
    assert (smtp.host, smtp.port, smtp.timeout) == ("smtp.gmail.com", 587, 10)
    assert smtp.started_tls and smtp.logged_in and len(smtp.sent) == 1
    assert smtp.sent[0]["Subject"] == "Update on your request"
    assert result["message_id"].startswith("<")


def test_demo_mode_redirects_and_marks_subject():
    FakeSMTP.instances.clear()
    result = send(demo_recipient="me@gmail.com")
    message = FakeSMTP.instances[-1].sent[0]
    assert result["status"] == "sent" and result["demo_redirect"] is True
    assert message["To"] == "me@gmail.com" and result["intended_recipient"] == "john@example.com"
    assert message["Subject"] == "[Demo: intended for john@example.com] Update on your request"


@pytest.mark.parametrize("kwargs,fragment", [
    ({"to": "not-an-email"}, "not a valid email"),
    ({"to": "john@example.com\nBcc: all@example.com"}, "single line"),
    ({"subject": "Hi\r\nBcc: x@example.com"}, "single line"),
    ({"to": "  "}, "recipient address is empty"),
    ({"subject": ""}, "subject is empty"),
    ({"body": "   "}, "body is empty"),
    ({"subject": "x" * 201}, "longer than 200"),
    ({"body": "x" * 5001}, "longer than 5000"),
])
def test_invalid_input_is_rejected_before_any_network_call(kwargs, fragment):
    FakeSMTP.instances.clear()
    result = send(**kwargs)
    assert result["status"] == "failed" and result["error_type"] == "invalid_input"
    assert fragment in result["message"]
    assert FakeSMTP.instances == []  # nothing was sent or even connected


def test_missing_credentials():
    result = send(app_password="")
    assert result["status"] == "failed" and result["error_type"] == "configuration"


@pytest.mark.parametrize("error,fail_at,error_type", [
    (smtplib.SMTPAuthenticationError(535, b"bad credentials app-password-1234"), "login", "authentication_failed"),
    (smtplib.SMTPRecipientsRefused({"john@example.com": (550, b"no such user")}), "send", "recipient_refused"),
    (TimeoutError("timed out"), "send", "timeout"),
    (socket.timeout("timed out"), "send", "timeout"),
    (smtplib.SMTPServerDisconnected("closed with app-password-1234"), "send", "smtp_error"),
    (ConnectionRefusedError("refused"), "send", "network_error"),
])
def test_smtp_failures_are_reported_never_raised_and_never_leak_the_password(error, fail_at, error_type):
    result = send(smtp_factory=factory(error, fail_at))
    assert result["status"] == "failed" and result["error_type"] == error_type
    assert PASSWORD not in result["message"]


def test_recipient_must_be_a_customer_in_the_database():
    FakeSMTP.instances.clear()
    result = send(to="attacker@evil.com")
    assert result["status"] == "failed" and result["error_type"] == "recipient_not_found"
    assert FakeSMTP.instances == []


def test_recipient_check_ignores_case_and_runs_before_the_demo_redirect():
    FakeSMTP.instances.clear()
    assert send(to="John@Example.com", demo_recipient="me@gmail.com")["status"] == "sent"
    FakeSMTP.instances.clear()
    result = send(to="attacker@evil.com", demo_recipient="me@gmail.com")
    assert result["error_type"] == "recipient_not_found" and FakeSMTP.instances == []


@pytest.mark.parametrize("body", [
    "Hi John, Sarah Cohen had the same issue.",
    "Hi John, see also sarah@example.com.",
    "Hi John, EMMA   johnson reported it too.",
])
def test_body_with_another_customers_data_is_not_sent(body):
    FakeSMTP.instances.clear()
    result = send(body=body)
    assert result["status"] == "failed" and result["error_type"] == "other_customer_data"
    assert FakeSMTP.instances == []


@pytest.mark.parametrize("body", [
    "Hi John Smith, your login issue is being handled. Contact john@example.com for updates.",
    "Hi John, Sarah from our billing team will call you.",  # a first name alone is not checked
    "Hi John, we spoke with Emma Johnsonville about it.",  # whole words only
])
def test_body_with_only_the_recipients_data_is_sent(body):
    assert send(body=body)["status"] == "sent"


def test_unreachable_database_fails_closed():
    FakeSMTP.instances.clear()
    result = send(connect=fake_db(error=OSError("connection refused for postgresql://agent:secret@localhost/db")))
    assert result["status"] == "failed" and result["error_type"] == "recipient_check_unavailable"
    assert "secret" not in result["message"] and "postgresql" not in result["message"]
    assert FakeSMTP.instances == []


def test_missing_database_url_fails_closed():
    result = send(database_url="")
    assert result["status"] == "failed" and result["error_type"] == "recipient_check_unavailable"


def test_lookup_reads_only_names_and_emails_and_closes_the_connection():
    connection = FakeConnection(CUSTOMERS)
    customers = gmail.load_customers("postgresql://x", connect=lambda url, connect_timeout=None: connection)
    assert customers == CUSTOMERS
    assert connection.queries == ["SELECT customer_name, email FROM support_requests"]
    assert connection.closed


def test_escaped_line_breaks_become_real_ones():
    escaped = r"Hi John,\n\nThanks.\r\nSupport Team"
    _, _, body = gmail.validate_email_request("a@example.com", "Hi", escaped)
    assert body == "Hi John,\n\nThanks.\nSupport Team"


def test_real_line_breaks_are_kept():
    _, _, body = gmail.validate_email_request("a@example.com", "Hi", "Hi John,\n\nThanks.")
    assert body == "Hi John,\n\nThanks."
