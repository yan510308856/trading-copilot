import os
from pathlib import Path

ROOT = Path(os.getenv("COPILOT_ROOT", Path(__file__).resolve().parents[2]))
DB_PATH = Path(os.getenv("COPILOT_DB_PATH", ROOT / "data/copilot.sqlite3"))


def load_yaml(name):
    import yaml

    return yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8"))


LIMITS = load_yaml("harness_defaults.yaml")
MODELS = {m["provider"]: m for m in load_yaml("models.yaml")["models"]}
