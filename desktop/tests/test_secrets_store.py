"""Unit tests for LocalConfigStore (0600 permissions, defaults, home_city, spend cap, env precedence)."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from lyra_desktop.secrets_store import DEFAULT_CONFIG_PATH, LocalConfigStore


def test_default_config_path_location() -> None:
    assert DEFAULT_CONFIG_PATH == Path.home() / ".config" / "lyra-charm" / "config.json"


def test_local_config_store_defaults_and_save_permissions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    cfg_path = tmp_path / "nested" / "config.json"
    store = LocalConfigStore(path=cfg_path)

    loaded = store.load()
    assert loaded == {
        "gemini_api_key": "",
        "ollama_model": "gemma4:12b",
        "gemini_model": "gemini-4-helium",
        "home_city": "",
        "monthly_spend_cap_usd": 20.0,
        "bridge_auth_token": "",
        "tailscale_bridge_url": "",
    }
    assert store.get_gemini_api_key() == ""
    assert store.get_home_city() == ""
    assert store.get_monthly_spend_cap_usd() == 20.0

    saved = store.save(
        gemini_api_key="DUMMY-TEST-SECRET-KEY",
        ollama_model="gemma4:26b",
        gemini_model="gemini-2.5-pro",
        home_city="Austin, TX",
        monthly_spend_cap_usd=50.0,
    )
    assert cfg_path.exists()
    mode = stat.S_IMODE(cfg_path.stat().st_mode)
    assert mode == 0o600

    assert saved["gemini_api_key"] == "DUMMY-TEST-SECRET-KEY"
    assert saved["ollama_model"] == "gemma4:26b"
    assert saved["gemini_model"] == "gemini-2.5-pro"
    assert saved["home_city"] == "Austin, TX"
    assert saved["monthly_spend_cap_usd"] == 50.0

    # Re-load from disk and test partial save preserves untouched fields
    store2 = LocalConfigStore(path=cfg_path)
    assert store2.get_gemini_api_key() == "DUMMY-TEST-SECRET-KEY"
    assert store2.get_home_city() == "Austin, TX"
    assert store2.get_monthly_spend_cap_usd() == 50.0

    partial = store2.save(ollama_model="gemma4:12b")
    assert partial["gemini_api_key"] == "DUMMY-TEST-SECRET-KEY"
    assert partial["ollama_model"] == "gemma4:12b"
    assert partial["gemini_model"] == "gemini-2.5-pro"
    assert partial["home_city"] == "Austin, TX"
    assert partial["monthly_spend_cap_usd"] == 50.0
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600


def test_legacy_three_key_config_backward_compatibility(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "gemini_api_key": "legacy-key",
                "ollama_model": "gemma4:12b",
                "gemini_model": "gemini-4-helium",
            }
        ),
        encoding="utf-8",
    )
    store = LocalConfigStore(path=cfg_path)
    loaded = store.load()
    assert loaded["gemini_api_key"] == "legacy-key"
    assert loaded["home_city"] == ""
    assert loaded["monthly_spend_cap_usd"] == 20.0


def test_env_api_key_precedence_over_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "config.json"
    store = LocalConfigStore(path=cfg_path)
    store.save(gemini_api_key="file-key-123")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert store.get_gemini_api_key() == "file-key-123"

    monkeypatch.setenv("GOOGLE_API_KEY", "google-env-key")
    assert store.get_gemini_api_key() == "google-env-key"

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-env-key")
    assert store.get_gemini_api_key() == "gemini-env-key"


def test_corrupt_config_file_falls_back_to_defaults(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{not valid json", encoding="utf-8")
    store = LocalConfigStore(path=cfg_path)
    assert store.load() == {
        "gemini_api_key": "",
        "ollama_model": "gemma4:12b",
        "gemini_model": "gemini-4-helium",
        "home_city": "",
        "monthly_spend_cap_usd": 20.0,
        "bridge_auth_token": "",
        "tailscale_bridge_url": "",
    }
