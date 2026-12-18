from runpy import run_path

from app import config


def test_root_override(tmp_path, monkeypatch):
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "harness_defaults.yaml").write_text("profile_min_occurrences: 7")
    (folder / "models.yaml").write_text("models: []")
    monkeypatch.setenv("COPILOT_ROOT", str(tmp_path))
    monkeypatch.delenv("COPILOT_DB_PATH", raising=False)
    settings = run_path(config.__file__)
    assert settings["ROOT"] == tmp_path
    assert settings["DB_PATH"] == tmp_path / "data/copilot.sqlite3"
    assert settings["LIMITS"]["profile_min_occurrences"] == 7
