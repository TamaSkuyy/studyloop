"""The nine model-callable study tools, grouped by concern.

Importing this package does not import generation/grading services; each tool
module imports the service it needs inside its handler so the harness stays
importable while those modules are being built.
"""

from __future__ import annotations

from app.agent.contracts import ToolSpec
from app.agent.tools import generate, grade, notes, sources, study

__all__ = ["build_tools"]


def build_tools() -> list[ToolSpec]:
    """Return all tool specs in stable, documented order."""

    return [
        *sources.SPECS,
        *study.SPECS,
        *generate.SPECS,
        *grade.SPECS,
        *notes.SPECS,
    ]
