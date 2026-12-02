"""Interfaz CLI del pipeline de licitaciones."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from licitaciones.config import RunConfig
from licitaciones.phase1 import run_phase1
from licitaciones.phase2 import run_phase2
from licitaciones.phase3 import run_phase3
from licitaciones.phase4 import run_phase4


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="licitaciones",
        description="Pipeline de extracción, filtrado y análisis de licitaciones públicas",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("phase1", "phase2", "phase3", "phase4"):
        p = sub.add_parser(cmd_name)
        p.add_argument("--date", type=str, default=None, help="Fecha objetivo YYYY-MM-DD")
        p.add_argument("--tz", type=str, default=None, help="Zona horaria (defecto: Europe/Madrid)")
        p.add_argument("--max-budget", type=float, default=None, help="PBL sin IVA máximo")
        p.add_argument("--budget-buffer", type=float, default=None, help="Margen superior auditoría")
        p.add_argument("--topic", type=str, default=None, help="Ámbito temático")
        if cmd_name == "phase3":
            p.add_argument(
                "--approved",
                action="store_true",
                help="Confirma la aprobación humana de las tablas de Fase 2",
            )
            p.add_argument(
                "--include",
                action="append",
                default=[],
                help="Expediente o candidate_id adicional a incluir en Fase 3",
            )
            p.add_argument(
                "--exclude",
                action="append",
                default=[],
                help="Expediente o candidate_id a excluir en Fase 3",
            )

    return parser


def _config_from_args(args: argparse.Namespace) -> RunConfig:
    cfg = RunConfig()
    if args.date:
        cfg.target_date = date.fromisoformat(args.date)
    if args.tz:
        cfg.tz_name = args.tz
    if args.max_budget is not None:
        cfg.max_budget = args.max_budget
    if args.budget_buffer is not None:
        cfg.safety_budget_buffer = args.budget_buffer
    if args.topic:
        cfg.topic = args.topic
    return cfg


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    cfg = _config_from_args(args)

    if args.command == "phase1":
        report = run_phase1(cfg)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if args.command == "phase2":
        summary = run_phase2(cfg)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "phase3":
        try:
            manifest = run_phase3(
                cfg,
                approved=bool(args.approved),
                include_ids=args.include,
                exclude_ids=args.exclude,
            )
        except PermissionError as exc:
            print(
                f"[GATE HUMANO] {exc} Revisa {cfg.processed_dir / 'phase2_audit_tables.md'}.",
                file=sys.stderr,
            )
            return 2
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    if args.command == "phase4":
        try:
            summary = run_phase4(cfg)
        except PermissionError as exc:
            print(
                f"[GATE HUMANO] {exc} Revisa {cfg.processed_dir / 'phase2_audit_tables.md'}.",
                file=sys.stderr,
            )
            return 2
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
