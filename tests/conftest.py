import pytest


@pytest.fixture(autouse=True)
def _isolate(tmp_path_factory, monkeypatch):
    """Tests never touch the real ~/.config/mole or ~/.cache/mole, and always start with the default theme."""
    d = tmp_path_factory.mktemp("xdg")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(d / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(d / "cache"))
    from mole.tui import theme as T
    T.apply("tokyonight")
    yield
    T.apply("tokyonight")
