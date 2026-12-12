"""Central runtime path resolver for Code / Config / Data separation.

Honors `HOMEBOT_DATA_DIR` and `HOMEBOT_MODELS_DIR` when set; falls back to
`data/` and `models/` relative to the server working directory for backwards
compatibility.
"""
import os
from pathlib import Path


def data_dir() -> Path:
    raw = os.environ.get("HOMEBOT_DATA_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path("data")


def models_dir() -> Path:
    raw = os.environ.get("HOMEBOT_MODELS_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path("models")


def data_path(*parts: str) -> Path:
    return data_dir().joinpath(*parts)


def models_path(*parts: str) -> Path:
    return models_dir().joinpath(*parts)
