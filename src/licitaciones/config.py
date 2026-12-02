"""Configuración de ejecución del pipeline de licitaciones."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


@dataclass
class RunConfig:
    """Parámetros de ejecución configurables por entorno y CLI."""

    target_date: date = field(
        default_factory=lambda: date.fromisoformat(os.getenv("LICIT_DATE", "2026-11-24"))
    )
    tz_name: str = field(default_factory=lambda: os.getenv("LICIT_TZ", "Europe/Madrid"))
    max_budget: float = field(
        default_factory=lambda: float(os.getenv("LICIT_MAX_BUDGET", "70000.0"))
    )
    safety_budget_buffer: float = field(
        default_factory=lambda: float(os.getenv("LICIT_BUDGET_BUFFER", "85000.0"))
    )
    topic: str = field(default_factory=lambda: os.getenv("LICIT_TOPIC", "web-software-ia"))
    base_dir: Path = field(default_factory=lambda: Path.cwd())

    @property
    def target_date_str(self) -> str:
        return self.target_date.isoformat()

    @property
    def raw_dir(self) -> Path:
        return self.base_dir / "data" / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.base_dir / "data" / "processed" / self.target_date_str

    @property
    def output_dir(self) -> Path:
        return self.base_dir / "output" / self.target_date_str
