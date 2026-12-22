"""Botler — General-purpose AI Agent powered by Microsoft Agent Framework, multi-provider LLMs, and MCP SDK 2.x."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version as _pkg_version
from pathlib import Path
import tomllib


def get_version() -> str:
    """Resolve Botler's single-source-of-truth version from pyproject.toml or installed package metadata."""
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            ver = str(data.get("project", {}).get("version") or "").strip()
            if ver:
                return ver
        except Exception:  # noqa: BLE001
            pass
    try:
        return _pkg_version("botler")
    except PackageNotFoundError:
        return "0.0.0-dev"


__version__ = get_version()
