import pytest

from aigovernor import config


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own state folder and config, so nothing touches a real install."""
    monkeypatch.setenv("AIGOV_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AIGOV_CONFIG", str(tmp_path / "home" / "config.json"))
    return tmp_path / "home"


@pytest.fixture
def cfg():
    c = config.load()
    c["gpu_poll_seconds"] = 0
    return c
