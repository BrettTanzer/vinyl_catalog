"""Configuration and credential storage for the PT-002 grouping experiment.

Secrets stay out of Git: credentials live in ``homeview_grouping_poc/local/``
(excluded by the experiment's ``.gitignore``) or come from environment
variables. Nothing in this module logs or prints credential values.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

POC_DIR = Path(__file__).resolve().parent.parent
LOCAL_DIR = POC_DIR / "local"
CONFIG_FILE = LOCAL_DIR / "config.json"
DEFAULT_CREDENTIALS_FILE = LOCAL_DIR / "credentials.txt"

ENV_ADDRESS = "PT002_HOMEVIEW_ADDRESS"
ENV_CLIENT_NAME = "PT002_CLIENT_NAME"
ENV_CREDENTIALS = "PT002_CREDENTIALS"
ENV_CREDENTIALS_FILE = "PT002_CREDENTIALS_FILE"
ENV_STREAM_URL = "PT002_STREAM_URL"

# Shown on the HomeView pairing screen and in its paired-devices list.
DEFAULT_CLIENT_NAME = "HA Green PT-002"


@dataclass(frozen=True)
class PocConfig:
    """Resolved experiment configuration (never contains the credential value)."""

    address: Optional[str]
    client_name: str
    credentials_file: Path
    stream_url: Optional[str] = None


def _read_config_file() -> dict:
    if not CONFIG_FILE.is_file():
        return {}
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_config(environ: Optional[dict] = None) -> PocConfig:
    """Resolve configuration from environment variables, then local/config.json.

    There is deliberately no hardcoded HomeView address: the device address
    must be configured for the local test environment.
    """
    env = os.environ if environ is None else environ
    file_cfg = _read_config_file()
    address = env.get(ENV_ADDRESS) or file_cfg.get("address") or None
    client_name = env.get(ENV_CLIENT_NAME) or file_cfg.get("client_name") or DEFAULT_CLIENT_NAME
    credentials_file = Path(
        env.get(ENV_CREDENTIALS_FILE)
        or file_cfg.get("credentials_file")
        or DEFAULT_CREDENTIALS_FILE
    )
    return PocConfig(
        address=address,
        client_name=str(client_name),
        credentials_file=credentials_file,
        stream_url=env.get(ENV_STREAM_URL) or file_cfg.get("stream_url") or None,
    )


def load_credentials(cfg: PocConfig, environ: Optional[dict] = None) -> Optional[str]:
    """Return stored pairing credentials, or None when not paired yet."""
    env = os.environ if environ is None else environ
    if value := env.get(ENV_CREDENTIALS):
        return value.strip()
    if cfg.credentials_file.is_file():
        value = cfg.credentials_file.read_text(encoding="utf-8").strip()
        return value or None
    return None


def save_credentials(cfg: PocConfig, credentials: str) -> Path:
    """Store pairing credentials in the gitignored local directory.

    Returns the path written. The credential value is never printed or logged.
    """
    if not credentials or not credentials.strip():
        raise ValueError("refusing to store empty credentials")
    path = cfg.credentials_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(credentials.strip() + "\n", encoding="utf-8")
    try:  # Restrict to the owner where the OS supports it (no-op on Windows ACLs).
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return path
