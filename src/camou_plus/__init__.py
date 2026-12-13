"""Camoucat with project-local storage."""

from .paths import get_paths

__version__ = "0.1.0"
__all__ = ["__version__", "Camoucat", "AsyncCamoucat", "get_paths"]


def __getattr__(name: str):
    # Keep --version and doctor usable even if a browser dependency is missing.
    if name in {"Camoucat", "AsyncCamoucat"}:
        from camoucore import camoucat

        return getattr(camoucat, name)
    raise AttributeError(name)
