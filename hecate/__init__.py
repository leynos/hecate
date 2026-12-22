"""Reusable Python hexagonal architecture checker."""

from __future__ import annotations

from pathlib import Path

from .assertions import AssertionResult
from .checker import ArchitectureCheckResult, check_architecture
from .cli import main
from .config import ConfigOverrides, HecateConfig, load_policy
from .diagnostics import (
    ArchitectureViolation,
    ArchitectureWarning,
    UnclassifiedModuleDiagnostic,
)
from .obligations import ObligationResult

__all__ = [
    "ArchitectureCheckResult",
    "ArchitectureViolation",
    "ArchitectureWarning",
    "AssertionResult",
    "ConfigOverrides",
    "HecateConfig",
    "ObligationResult",
    "Path",
    "UnclassifiedModuleDiagnostic",
    "check_architecture",
    "load_policy",
    "main",
]
