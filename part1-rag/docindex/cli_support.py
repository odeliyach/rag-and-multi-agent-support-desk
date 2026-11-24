"""Shared command-line plumbing: console setup and uniform error handling."""

from __future__ import annotations

import logging
import sys
import traceback
from typing import Callable

from .errors import UNEXPECTED_ERROR_EXIT_CODE, DocIndexError, NoResultsError


def setup_console(verbose: bool) -> None:
    """UTF-8 output on every platform (the Windows console defaults to cp1252) and logging."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # line_buffering keeps progress lines in order with warnings, even when piped.
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )
    # Third-party HTTP clients log request URLs at INFO/DEBUG; keep them quiet.
    for noisy in ("httpx", "httpcore", "google_genai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def run_cli(main: Callable[[], int], verbose: bool) -> int:
    """Run ``main`` and translate exceptions into a clean message + exit code.

    Expected errors print a one-line message. Unexpected errors print a short notice
    (the full traceback only with --verbose).
    """
    try:
        return main()
    except NoResultsError as exc:
        print(str(exc))
        return exc.exit_code
    except DocIndexError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        if verbose:
            traceback.print_exc()
        return exc.exit_code
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        print(f"Unexpected error ({type(exc).__name__}). Re-run with --verbose for details.",
              file=sys.stderr)
        if verbose:
            traceback.print_exc()
        return UNEXPECTED_ERROR_EXIT_CODE
