"""Run the support desk flow over HTTP (Langflow's /api/v1/run endpoint).

Examples (from the part2-langflow folder):
    python scripts/run_flow.py "Which open high-priority requests do we have?"
    python scripts/run_flow.py "Email her that we are on it" --session demo-1
    python scripts/run_flow.py --demo            # the 7-message demo conversation, one session

Configuration comes from part2-langflow/.env: LANGFLOW_URL, LANGFLOW_API_KEY, FLOW_ID.
Every run is saved as a Markdown transcript in runs/ (the API key is never written or printed).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
MAX_MESSAGE_CHARS = 2000
REQUEST_TIMEOUT_SECONDS = 60
DEMO_PAUSE_SECONDS = 20

DEMO_MESSAGES = [
    "Hi, what can you help me with?",
    "Which open high-priority requests do we have right now?",
    "A customer just wrote: 'Hi, this is Sarah Cohen, I was charged twice this month.' "
    "What's going on with her account?",
    "Email her that we're on it and ask for the invoice number.",
    "What about Rachel Green's request?",
    "Send an update email.",
    "Thanks, that's all for now.",
]


class FlowRunError(Exception):
    """A user-facing error with a clean message."""


def validate_message(message: str) -> str:
    message = (message or "").strip()
    if not message:
        raise FlowRunError("The message is empty.")
    if len(message) > MAX_MESSAGE_CHARS:
        raise FlowRunError(f"The message is longer than {MAX_MESSAGE_CHARS} characters.")
    return message


def load_config() -> tuple[str, str, str]:
    load_dotenv(ROOT / ".env", override=False)
    values = {name: os.environ.get(name, "").strip() for name in ("LANGFLOW_URL", "LANGFLOW_API_KEY", "FLOW_ID")}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise FlowRunError(f"Missing in part2-langflow/.env: {', '.join(missing)}")
    return values["LANGFLOW_URL"].rstrip("/"), values["LANGFLOW_API_KEY"], values["FLOW_ID"]


def extract_text(payload: dict) -> str:
    """Pull the chat answer out of Langflow's run response."""
    try:
        return payload["outputs"][0]["outputs"][0]["results"]["message"]["text"]
    except (KeyError, IndexError, TypeError):
        pass
    # Fallback: first "text" value anywhere in the response.
    stack = [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if isinstance(item.get("text"), str) and item["text"].strip():
                return item["text"]
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(reversed(item))
    raise FlowRunError("The response did not contain a chat message.")


def run_message(message: str, session_id: str, base_url: str, api_key: str, flow_id: str) -> tuple[str, float]:
    message = validate_message(message)
    url = f"{base_url}/api/v1/run/{flow_id}"
    body = {"input_value": message, "input_type": "chat", "output_type": "chat", "session_id": session_id}
    started = time.perf_counter()
    try:
        response = requests.post(url, json=body, headers={"x-api-key": api_key}, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.Timeout:
        raise FlowRunError(f"Langflow did not answer within {REQUEST_TIMEOUT_SECONDS} seconds.") from None
    except requests.ConnectionError:
        raise FlowRunError(f"Could not connect to Langflow at {base_url}. Is it running?") from None
    seconds = time.perf_counter() - started
    if response.status_code in (401, 403):
        raise FlowRunError("Langflow rejected the API key (check LANGFLOW_API_KEY).")
    if response.status_code == 404:
        raise FlowRunError("Flow not found (check FLOW_ID).")
    if response.status_code != 200:
        raise FlowRunError(f"Langflow returned HTTP {response.status_code}: {response.text[:300]}")
    return extract_text(response.json()), seconds


def save_transcript(session_id: str, turns: list[tuple[str, str, float]]) -> Path:
    RUNS_DIR.mkdir(exist_ok=True)
    path = RUNS_DIR / f"http_run_{datetime.now():%Y%m%d_%H%M%S}.md"
    lines = [f"# HTTP POST run ({datetime.now():%Y-%m-%d %H:%M})", "", f"Session: `{session_id}`", ""]
    for i, (user, answer, seconds) in enumerate(turns, start=1):
        lines += [f"## {i}. User", "", user, "", f"**Assistant** ({seconds:.1f}s):", "", answer, ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send messages to the Langflow support desk flow over HTTP.")
    parser.add_argument("message", nargs="?", help="Message to send.")
    parser.add_argument("--session", default=None, help="Session id (reuse it to continue a conversation).")
    parser.add_argument("--demo", action="store_true", help="Run the 7-message demo conversation.")
    parser.add_argument(
        "--pause",
        type=float,
        default=DEMO_PAUSE_SECONDS,
        help="Seconds to wait between demo messages (Groq free tier: 8,000 tokens per minute).",
    )
    args = parser.parse_args(argv)
    if not args.demo and not args.message:
        parser.error("give a message or --demo")

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    session_id = args.session or f"http-{uuid.uuid4().hex[:8]}"
    messages = DEMO_MESSAGES if args.demo else [args.message]
    turns = []
    try:
        base_url, api_key, flow_id = load_config()
        for i, message in enumerate(messages):
            if i and args.pause > 0:
                time.sleep(args.pause)
            print(f"\nUser: {message}")
            answer, seconds = run_message(message, session_id, base_url, api_key, flow_id)
            print(f"Assistant ({seconds:.1f}s): {answer}")
            turns.append((message, answer, seconds))
    except FlowRunError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if turns:
            print(f"\nTranscript saved to {save_transcript(session_id, turns).relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
