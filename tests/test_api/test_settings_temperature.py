"""温度配置保存、读取与工作区重载。"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dochris.api.app import create_app
from dochris.settings import Settings, reset_settings

pytestmark = pytest.mark.fast


@pytest.mark.parametrize("temperature", [0.0, 0.65])
def test_temperature_round_trips_through_config_status_and_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, temperature: float
) -> None:
    monkeypatch.setenv("WORKSPACE", str(tmp_path))
    monkeypatch.setenv("LLM_TEMPERATURE", "0.1")
    monkeypatch.setenv("DOCHRIS_PRELOAD_EMBEDDING", "false")
    with TestClient(create_app()) as client:
        saved = client.put("/api/v1/config", json={"temperature": temperature})
        assert saved.status_code == 200
        assert (tmp_path / ".env").read_text(encoding="utf-8") == f"LLM_TEMPERATURE={temperature}\n"
        assert saved.json()["temperature"] == temperature
        assert client.get("/api/v1/status").json()["config"]["temperature"] == temperature

        monkeypatch.delenv("LLM_TEMPERATURE")
        reset_settings()
        assert client.get("/api/v1/config").json()["temperature"] == temperature


@pytest.mark.parametrize("raw", ["invalid", "nan", "inf", "-inf"])
def test_invalid_temperature_uses_numeric_default(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("LLM_TEMPERATURE", raw)
    assert Settings.from_env().llm_temperature == 0.1
