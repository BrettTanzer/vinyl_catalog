"""Tests for PT-002 configuration and credential storage (no pyatv needed)."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from grouping_poc import config  # noqa: E402

# A machine-local, gitignored local/config.json may exist on dev machines;
# tests must not depend on it.
_NO_CONFIG_FILE = mock.patch.object(
    config, "CONFIG_FILE", Path(tempfile.gettempdir()) / "pt002-nonexistent-config.json"
)


class LoadConfigTests(unittest.TestCase):
    def test_defaults_without_env_or_file(self):
        with _NO_CONFIG_FILE:
            cfg = config.load_config(environ={})
        self.assertIsNone(cfg.address)
        self.assertEqual(cfg.client_name, config.DEFAULT_CLIENT_NAME)
        self.assertEqual(cfg.credentials_file, config.DEFAULT_CREDENTIALS_FILE)

    def test_env_overrides(self):
        cfg = config.load_config(
            environ={
                config.ENV_ADDRESS: "192.168.4.99",
                config.ENV_CLIENT_NAME: "Test Client",
                config.ENV_CREDENTIALS_FILE: r"C:\tmp\creds.txt",
            }
        )
        self.assertEqual(cfg.address, "192.168.4.99")
        self.assertEqual(cfg.client_name, "Test Client")
        self.assertEqual(cfg.credentials_file, Path(r"C:\tmp\creds.txt"))

    def test_no_hardcoded_homeview_address(self):
        """The HomeView address must come from configuration, never a default."""
        with _NO_CONFIG_FILE:
            cfg = config.load_config(environ={})
        self.assertIsNone(cfg.address)


class CredentialTests(unittest.TestCase):
    def _cfg(self, path: Path) -> config.PocConfig:
        return config.PocConfig(
            address=None,
            client_name="t",
            credentials_file=path,
        )

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(Path(tmp) / "local" / "credentials.txt")
            written = config.save_credentials(cfg, "aa:bb:cc:dd")
            self.assertTrue(written.is_file())
            self.assertEqual(config.load_credentials(cfg, environ={}), "aa:bb:cc:dd")

    def test_save_rejects_empty_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(Path(tmp) / "credentials.txt")
            with self.assertRaises(ValueError):
                config.save_credentials(cfg, "   ")

    def test_env_credentials_take_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(Path(tmp) / "credentials.txt")
            config.save_credentials(cfg, "file-value")
            value = config.load_credentials(cfg, environ={config.ENV_CREDENTIALS: "env-value"})
            self.assertEqual(value, "env-value")

    def test_missing_credentials_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(Path(tmp) / "credentials.txt")
            self.assertIsNone(config.load_credentials(cfg, environ={}))


class GitExclusionTests(unittest.TestCase):
    def test_default_credentials_path_is_gitignored(self):
        """The default credential location must be inside the ignored local/ dir."""
        self.assertEqual(config.DEFAULT_CREDENTIALS_FILE.parent, config.LOCAL_DIR)
        gitignore = (config.POC_DIR / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("local/", gitignore.splitlines())


if __name__ == "__main__":
    unittest.main()
