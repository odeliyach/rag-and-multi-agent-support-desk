"""Configuration loaded from environment variables / a ``.env`` file.

Secrets are read here and passed explicitly to the components that need them.
Nothing in this module (or anywhere else) prints their values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from .errors import ConfigError

#: ``part1-rag/.env``, resolved relative to this package, so the CLI works from any working directory.
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

#: Embedding model required by the assignment.
EMBEDDING_MODEL = "gemini-embedding-001"

#: Output dimensionality requested from Gemini (and the size of the ``vector`` column).
#: 1536 is one of the recommended Matryoshka sizes and stays under pgvector's
#: 2000-dimension limit for HNSW indexes on the ``vector`` type.
EMBEDDING_DIM = 1536


@dataclass(frozen=True)
class Settings:
    """Runtime settings. ``repr`` hides the secret values."""

    gemini_api_key: str = field(repr=False)
    postgres_url: str = field(repr=False)


def _read_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(
            f"Environment variable {name} is not set. "
            f"Copy .env.example to .env in the part1-rag folder and fill it in."
        )
    return value


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from the process environment, falling back to ``.env``.

    Variables already set in the environment take precedence over the file.
    """
    load_dotenv(env_file or ENV_FILE, override=False)
    return Settings(
        gemini_api_key=_read_env("GEMINI_API_KEY"),
        postgres_url=_read_env("POSTGRES_URL"),
    )
