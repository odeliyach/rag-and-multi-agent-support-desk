"""Generate the sample documents in ``sample_docs/`` (deterministic, re-runnable).

    python scripts/make_sample_docs.py

Creates:
    support_kb.pdf        - customer support knowledge base (login, account access, 2FA, technical)
    billing_policy.docx   - billing, refunds and subscriptions, including a table
    empty.pdf             - a PDF with a page but no text (simulates a scanned document)
    notes.txt             - an unsupported file type

Requires the dev dependency ``fpdf2`` (see requirements-dev.txt).
"""

from __future__ import annotations

import argparse
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "sample_docs"

SUPPORT_KB = [
    ("Acme Cloud - Customer Support Knowledge Base", None),
    ("About this guide", [
        "This knowledge base helps support agents resolve the most common customer requests "
        "quickly and consistently. Each section describes the symptoms, the likely causes and "
        "the recommended resolution steps. Escalate to the engineering team only after the "
        "documented steps have been completed.",
    ]),
    ("Login issues", [
        "Customers who cannot log in usually see the message \"Invalid email or password\". "
        "First confirm that the customer is using the email address registered on the account, "
        "and that Caps Lock is off. Passwords are case-sensitive.",
        "If the credentials are correct but login still fails, ask the customer to clear the "
        "browser cache and cookies, or to try a private window. Outdated browser extensions, "
        "especially password managers, are a frequent cause of failed sign-in attempts.",
        "After five failed login attempts the account is locked for 15 minutes as a security "
        "measure. Do not unlock it manually unless the customer has verified their identity.",
    ]),
    ("Password reset", [
        "Customers can reset their password from the sign-in page by selecting \"Forgot password\". "
        "The reset link is valid for 30 minutes and can be used only once. If the email does not "
        "arrive within five minutes, ask the customer to check the spam folder and confirm that "
        "no-reply@acmecloud.example is not blocked.",
    ]),
    ("Account access and locked accounts", [
        "An account may be suspended after repeated failed payments or a security review. "
        "Suspended accounts cannot be accessed until the outstanding issue is resolved. "
        "Verify the customer's identity with the account email and the last four digits of the "
        "payment method before discussing account details.",
        "If a customer no longer has access to the registered email address, open an Account "
        "Access request with High priority and attach proof of ownership. Ownership changes are "
        "approved by the security team within one business day.",
    ]),
    ("Two-factor authentication", [
        "Two-factor authentication (2FA) adds a one-time code from an authenticator app to the "
        "login process. If a customer lost their phone, they can sign in with one of the ten "
        "backup codes generated during setup. When no backup codes are available, the 2FA reset "
        "follows the same identity verification as a locked account.",
    ]),
    ("Technical support and performance", [
        "For slow dashboards or timeouts, collect the browser name and version, the approximate "
        "time of the problem and a screenshot of any error message. Check the public status page "
        "for ongoing incidents before troubleshooting further.",
        "API errors with status 500 or 503 are usually temporary. Ask the customer to retry with "
        "exponential backoff. Persistent errors for more than 30 minutes should be escalated to "
        "the on-call engineer.",
    ]),
    ("Priority levels and response times", [
        "High priority: the customer cannot access the service or a security issue is suspected. "
        "First response within 4 hours. Medium priority: a feature is degraded or a billing "
        "question needs an answer. First response within one business day. Low priority: general "
        "questions and feature requests. First response within three business days.",
    ]),
]

BILLING_POLICY = [
    ("Acme Cloud - Billing, Refunds and Subscriptions Policy", None),
    ("Billing cycle", [
        "Subscriptions are billed in advance on the same day each month, or each year for annual "
        "plans. Invoices are emailed to the billing contact and are also available under "
        "Settings > Billing > Invoices.",
        "If a payment fails, we retry automatically after 3, 5 and 7 days. The customer receives an "
        "email after each failed attempt. After the third failed retry the account is suspended "
        "until the balance is paid.",
    ]),
    ("Refund policy", [
        "Annual plans can be refunded in full within 14 days of purchase. Monthly plans are not "
        "refundable, but the customer keeps access until the end of the paid period. Duplicate "
        "charges are always refunded in full, usually within 5 to 10 business days.",
        "Refund requests above 500 USD require approval from a billing team lead before they are "
        "processed.",
    ]),
    ("Plans", "TABLE"),
    ("Changing or cancelling a subscription", [
        "Upgrades take effect immediately and the price difference is prorated. Downgrades take "
        "effect at the start of the next billing cycle. Customers can cancel at any time from "
        "Settings > Billing; data is kept for 30 days after cancellation and then permanently "
        "deleted.",
    ]),
]

PLANS_TABLE = [
    ("Plan", "Monthly price", "Annual price", "Users", "Support"),
    ("Starter", "19 USD", "190 USD", "Up to 3", "Email, 3 business days"),
    ("Business", "49 USD", "490 USD", "Up to 25", "Email and chat, 1 business day"),
    ("Enterprise", "Custom", "Custom", "Unlimited", "Dedicated manager, 4 hours"),
]


def make_support_pdf(path: Path) -> None:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.set_margins(20, 20, 20)
    pdf.add_page()
    for title, paragraphs in SUPPORT_KB:
        if paragraphs is None:
            pdf.set_font("Helvetica", "B", 16)
            pdf.multi_cell(0, 9, title)
            pdf.ln(4)
            continue
        pdf.set_font("Helvetica", "B", 12)
        pdf.multi_cell(0, 7, title)
        pdf.ln(2)
        pdf.set_font("Helvetica", "", 11)
        for paragraph in paragraphs:
            pdf.multi_cell(0, 6, paragraph)
            pdf.ln(4)
    pdf.output(str(path))


def make_billing_docx(path: Path) -> None:
    import docx

    document = docx.Document()
    for title, paragraphs in BILLING_POLICY:
        if paragraphs is None:
            document.add_heading(title, level=0)
        elif paragraphs == "TABLE":
            document.add_heading(title, level=1)
            table = document.add_table(rows=0, cols=len(PLANS_TABLE[0]))
            table.style = "Table Grid"
            for row in PLANS_TABLE:
                cells = table.add_row().cells
                for cell, value in zip(cells, row):
                    cell.text = value
        else:
            document.add_heading(title, level=1)
            for paragraph in paragraphs:
                document.add_paragraph(paragraph)
    document.save(str(path))


def make_empty_pdf(path: Path) -> None:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.set_fill_color(200, 200, 200)
    pdf.rect(30, 30, 150, 200, style="F")  # a "scanned image" with no text layer
    pdf.output(str(path))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output folder.")
    out: Path = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)

    make_support_pdf(out / "support_kb.pdf")
    make_billing_docx(out / "billing_policy.docx")
    make_empty_pdf(out / "empty.pdf")
    (out / "notes.txt").write_text("Plain text files are not supported by the indexer.\n", encoding="utf-8")
    for f in sorted(out.iterdir()):
        print(f"wrote {f.name} ({f.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
