"""Application errors.

Every expected failure is raised as a subclass of :class:`DocIndexError`. The CLI
catches them, prints the message (never a traceback, never a secret) and exits
with the error's ``exit_code``, so scripts can tell failures apart.
"""

from __future__ import annotations


class DocIndexError(Exception):
    """Base class for all expected, user-facing errors."""

    exit_code: int = 1


class NoResultsError(DocIndexError):
    """A search returned nothing (empty table, or nothing above --min-score).

    Exit code 1 follows the ``grep`` convention: "ran fine, matched nothing".
    """

    exit_code = 1


class ConfigError(DocIndexError):
    """Missing or invalid configuration (environment variables, CLI arguments)."""

    exit_code = 2


class InputFileNotFoundError(DocIndexError):
    """The file passed with --file does not exist or is not a regular file."""

    exit_code = 3


class UnsupportedFileTypeError(DocIndexError):
    """The file is not a PDF or DOCX (checked by extension and by content)."""

    exit_code = 4


class DocumentReadError(DocIndexError):
    """The file looks like a PDF/DOCX but cannot be opened (corrupt or encrypted)."""

    exit_code = 4


class NoExtractableTextError(DocIndexError):
    """The document opened fine but contains no text (e.g. a scanned PDF)."""

    exit_code = 5


class EmbeddingError(DocIndexError):
    """The Gemini embedding API call failed (auth, quota, network, bad response)."""

    exit_code = 6


class DatabaseError(DocIndexError):
    """PostgreSQL connection or query failure."""

    exit_code = 7


#: Exit code for unexpected (programming) errors.
UNEXPECTED_ERROR_EXIT_CODE = 10
