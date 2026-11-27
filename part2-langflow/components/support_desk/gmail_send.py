"""Gmail Send: a Langflow tool component that sends one email through Gmail SMTP.

How to use in Langflow: Components sidebar > New Custom Component, replace the code with
this file, then turn on Tool Mode and connect its Toolset output to the Response Agent's
Tools input. Set the non-tool fields from Global Variables:
    Gmail Address       -> GMAIL_ADDRESS   (Generic)
    Gmail App Password  -> GMAIL_APP_PASSWORD (Credential)
    Demo Recipient      -> DEMO_RECIPIENT  (Generic, optional)
    Database URL        -> SUPPORT_DB_URL  (Generic, read-only role)

Design:
* The agent fills in only `to`, `subject` and `body` (the tool-mode inputs).
* Inputs are validated before any network call: address format, no line breaks in
  headers (prevents header injection), non-empty fields, length limits.
* Guardrails in code, checked against support_requests before sending (one read-only query):
  the recipient must be a customer email in the table, and the body must not contain another
  customer's email address or full name. If the database cannot be reached, nothing is sent
  (fail closed). This is a light check, not a full PII scanner: first names alone and other
  kinds of personal data are not detected.
* Demo mode: when Demo Recipient is set, every email goes there instead and the subject
  says who it was meant for. The sample customers have fake @example.com addresses.
* The tool never raises. It returns a structured result (status sent/failed, a reason
  and a plain-language message) so the agent can report failures honestly.
* Secrets are never logged or returned.
"""

from __future__ import annotations

import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import make_msgid

from lfx.custom.custom_component.component import Component
from lfx.io import MessageTextInput, MultilineInput, Output, SecretStrInput
from lfx.schema.data import Data

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_TIMEOUT_SECONDS = 10
DB_CONNECT_TIMEOUT_SECONDS = 5
CUSTOMERS_QUERY = "SELECT customer_name, email FROM support_requests"
MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 5000
_EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


class EmailValidationError(ValueError):
    """Raised for invalid tool input. The message is safe to show to the agent."""


def unescape_line_breaks(body: str) -> str:
    r"""Turn escaped line breaks (a backslash followed by "n") into real ones.

    The model sometimes writes the body as a JSON-style string, so the email showed
    "Hi John,\n\nWe are..." literally (seen live 2026-11-26). A plain email body has no
    reason to contain a backslash followed by n, so replacing it is safe.
    """
    return body.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "    ")


def validate_email_request(to: str, subject: str, body: str) -> tuple[str, str, str]:
    """Return the cleaned (to, subject, body) or raise EmailValidationError."""
    body = unescape_line_breaks(body or "")
    to, subject, body = (to or "").strip(), (subject or "").strip(), body.strip()
    if not to:
        raise EmailValidationError("The recipient address is empty.")
    if not subject:
        raise EmailValidationError("The subject is empty.")
    if not body:
        raise EmailValidationError("The email body is empty.")
    for name, value in (("recipient", to), ("subject", subject)):
        if "\r" in value or "\n" in value:
            raise EmailValidationError(f"The {name} must be a single line.")
    if not _EMAIL_PATTERN.match(to):
        raise EmailValidationError(f"'{to}' is not a valid email address.")
    if len(subject) > MAX_SUBJECT_CHARS:
        raise EmailValidationError(f"The subject is longer than {MAX_SUBJECT_CHARS} characters.")
    if len(body) > MAX_BODY_CHARS:
        raise EmailValidationError(f"The body is longer than {MAX_BODY_CHARS} characters.")
    return to, subject, body


class CustomerLookupError(RuntimeError):
    """The customer list could not be read. The message is safe to show."""


def load_customers(database_url: str, connect=None) -> list[tuple[str, str]]:
    """Return (customer_name, email) pairs from support_requests, or raise CustomerLookupError."""
    if not (database_url or "").strip():
        raise CustomerLookupError("The database connection for the recipient check is not configured.")
    if connect is None:
        import psycopg2

        connect = psycopg2.connect
    conn = None
    try:
        conn = connect(database_url, connect_timeout=DB_CONNECT_TIMEOUT_SECONDS)
        with conn.cursor() as cursor:
            cursor.execute(CUSTOMERS_QUERY)
            return [(name or "", email or "") for name, email in cursor.fetchall()]
    except Exception as exc:  # noqa: BLE001 - any database error means: do not send
        raise CustomerLookupError(
            f"The customer database could not be reached ({type(exc).__name__}), so the recipient "
            "could not be verified."
        ) from None
    finally:
        if conn is not None:
            conn.close()


def _contains_email(text: str, email: str) -> bool:
    return re.search(rf"(?<![\w.+-]){re.escape(email)}(?![\w-])", text, re.IGNORECASE) is not None


def _contains_full_name(text: str, name: str) -> bool:
    parts = name.split()
    if len(parts) < 2:  # first names alone give too many false positives
        return False
    pattern = r"\s+".join(re.escape(part) for part in parts)
    return re.search(rf"(?<!\w){pattern}(?!\w)", text, re.IGNORECASE) is not None


def check_against_customers(to: str, body: str, customers: list[tuple[str, str]]) -> dict | None:
    """Return a failure result if the email must not be sent, else None."""
    recipient = to.lower()
    own_names = {name.lower() for name, email in customers if email.lower() == recipient}
    if not own_names:
        return _failed(
            "recipient_not_found",
            f"{to} is not a customer email in the support database, so the email was not sent.",
        )
    for name, email in customers:
        if email.lower() == recipient or name.lower() in own_names:
            continue
        if (email and _contains_email(body, email)) or _contains_full_name(body, name):
            return _failed(
                "other_customer_data",
                "The email body mentions another customer, so it was not sent. Remove other "
                "customers' names and email addresses and try again.",
            )
    return None


def apply_demo_redirect(to: str, subject: str, demo_recipient: str) -> tuple[str, str, bool]:
    """In demo mode, send to the demo address and note the intended recipient in the subject."""
    demo_recipient = (demo_recipient or "").strip()
    if not demo_recipient:
        return to, subject, False
    return demo_recipient, f"[Demo: intended for {to}] {subject}", True


def send_email(
    to: str,
    subject: str,
    body: str,
    sender: str,
    app_password: str,
    demo_recipient: str = "",
    database_url: str = "",
    smtp_factory=smtplib.SMTP,
    connect=None,
) -> dict:
    """Validate and send one email. Never raises: returns a result dictionary."""
    try:
        to, subject, body = validate_email_request(to, subject, body)
    except EmailValidationError as exc:
        return _failed("invalid_input", str(exc))

    sender, app_password = (sender or "").strip(), (app_password or "").strip()
    if not sender or not app_password:
        return _failed("configuration", "The Gmail sender address or app password is not configured.")

    try:
        customers = load_customers(database_url, connect)
    except CustomerLookupError as exc:
        return _failed("recipient_check_unavailable", str(exc))
    rejection = check_against_customers(to, body, customers)
    if rejection:
        return rejection

    recipient, final_subject, redirected = apply_demo_redirect(to, subject, demo_recipient)
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = final_subject
    message["Message-ID"] = make_msgid(domain=sender.split("@")[-1] or "gmail.com")
    message.set_content(body)

    try:
        with smtp_factory(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(sender, app_password)
            smtp.send_message(message)
    except smtplib.SMTPAuthenticationError:
        return _failed("authentication_failed", "Gmail rejected the login. Check the Gmail address and app password.")
    except smtplib.SMTPRecipientsRefused:
        return _failed("recipient_refused", f"Gmail refused the recipient address {recipient}.")
    except (TimeoutError, socket.timeout):
        return _failed("timeout", f"Gmail did not respond within {SMTP_TIMEOUT_SECONDS} seconds.")
    except smtplib.SMTPException as exc:
        return _failed("smtp_error", f"Gmail returned an error: {_scrub(str(exc), app_password)}")
    except OSError as exc:
        return _failed("network_error", f"Could not reach Gmail: {_scrub(str(exc), app_password)}")

    return {
        "status": "sent",
        "to": recipient,
        "intended_recipient": to,
        "demo_redirect": redirected,
        "subject": final_subject,
        "message_id": message["Message-ID"],
        "message": f"Email sent to {recipient}" + (f" (demo mode, intended for {to})." if redirected else "."),
    }


def _failed(error_type: str, message: str) -> dict:
    return {"status": "failed", "error_type": error_type, "message": message}


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


class GmailSendComponent(Component):
    display_name = "Gmail Send"
    description = (
        "Send one email from the support desk Gmail account. Use only after the user explicitly "
        "asked to send an email, and only to an address verified in the database findings. "
        "Returns status 'sent' or 'failed' with a reason."
    )
    icon = "mail"
    name = "GmailSend"

    inputs = [
        MessageTextInput(name="to", display_name="To", info="Recipient email address.", tool_mode=True),
        MessageTextInput(name="subject", display_name="Subject", info="Email subject (one line).", tool_mode=True),
        MultilineInput(name="body", display_name="Body", info="Plain-text email body.", tool_mode=True),
        MessageTextInput(
            name="gmail_address",
            display_name="Gmail Address",
            info="Sender address. Use the GMAIL_ADDRESS global variable.",
        ),
        SecretStrInput(
            name="gmail_app_password",
            display_name="Gmail App Password",
            info="A Google App Password (not the account password). Use the GMAIL_APP_PASSWORD global variable.",
        ),
        MessageTextInput(
            name="demo_recipient",
            display_name="Demo Recipient",
            info="Optional. If set, every email is sent to this address instead. Use DEMO_RECIPIENT.",
            required=False,
        ),
        MessageTextInput(
            name="database_url",
            display_name="Database URL",
            info="Used to check the recipient and body against support_requests. Use SUPPORT_DB_URL (read-only role).",
        ),
    ]

    outputs = [Output(display_name="Result", name="result", method="send")]

    def send(self) -> Data:
        result = send_email(
            to=self.to,
            subject=self.subject,
            body=self.body,
            sender=self.gmail_address,
            app_password=self.gmail_app_password,
            demo_recipient=self.demo_recipient,
            database_url=self.database_url,
        )
        if result["status"] == "sent":
            redirect_note = " (demo redirect)" if result["demo_redirect"] else ""
            self.log(f"Email sent to {result['to']}{redirect_note}, message id {result['message_id']}")
        else:
            self.log(f"Email not sent: {result['error_type']}: {result['message']}")
        self.status = result["message"]
        return Data(data=result)
