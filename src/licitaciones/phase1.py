"""Fase 1: Ingesta estructurada multi-fuente, filtrado de fecha/competitividad y conciliación."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from licitaciones.config import RunConfig
from licitaciones.http_client import SequentialHttpClient
from licitaciones.ingest.placsp import ingest_atom_feed
from licitaciones.ingest.regional import (
    fetch_catalunya_socrata,
    fetch_madrid_atom,
    fetch_navarra_ckan,
)
from licitaciones.models import TenderRecord

PLACSP_643_URL = (
    "https://contrataciondelestado.es/sindicacion/sindicacion_643/"
    "licitacionesPerfilesContratanteCompleto3.atom"
)
PLACSP_1044_URL = (
    "https://contrataciondelestado.es/sindicacion/sindicacion_1044/"
    "PlataformasAgregadasSinMenores.atom"
)

EXCLUDED_PROC_CODES = {"11"}  # Contrato menor en CODICE
EXCLUDED_TITLE_RE = re.compile(
    r"\b(?:contrato\s+menor|contracte\s+menor|encargo\s+a\s+medio\s+propio|"
    r"enc[aà]rrec\s+a\s+mitj[aà]\s+propi|consulta\s+preliminar\s+de(?:l)?\s+mercado|"
    r"consulta\s+preliminar)\b",
    re.IGNORECASE,
)


def _norm_exp(exp: str) -> str:
    return re.sub(r"\s+", "", exp).upper()


def _exclusion_reason(tender: TenderRecord) -> str | None:
    if (tender.status_code or "").upper() == "PRE":
        return "anuncio_previo_PRE"
    if (tender.procedure_code or "").strip() in EXCLUDED_PROC_CODES:
        return "contrato_menor_proc_11"
    if EXCLUDED_TITLE_RE.search(tender.title or ""):
        return "exclusion_por_titulo_menor_encargo_consulta"
    return None


def _merge_enrichment(base: TenderRecord, extra: TenderRecord, note: str) -> TenderRecord:
    """Enriquece un TenderRecord existente con datos de una fuente autonómica."""
    updated = base.model_copy(deep=True)
    if updated.pbl_sin_iva is None and extra.pbl_sin_iva is not None:
        updated.pbl_sin_iva = extra.pbl_sin_iva
    if updated.pbl_con_iva is None and extra.pbl_con_iva is not None:
        updated.pbl_con_iva = extra.pbl_con_iva
    if updated.vec is None and extra.vec is not None:
        updated.vec = extra.vec
    if not updated.url_json_licitacio and extra.url_json_licitacio:
        updated.url_json_licitacio = extra.url_json_licitacio
    if not updated.link and extra.link:
        updated.link = extra.link
    if not updated.deadline_date and extra.deadline_date:
        updated.deadline_date = extra.deadline_date
        updated.deadline_time = extra.deadline_time
    for cpv in extra.cpv_codes:
        if cpv not in updated.cpv_codes:
            updated.cpv_codes.append(cpv)
    if extra.lots and (
        not updated.lots
        or all(l.pbl_con_iva is None for l in updated.lots)
    ):
        updated.lots = extra.lots
    existing_urls = {(d.doc_type, d.url) for d in updated.documents}
    for doc in extra.documents:
        if (doc.doc_type, doc.url) not in existing_urls:
            updated.documents.append(doc)
            existing_urls.add((doc.doc_type, doc.url))
    updated.reconciliation_notes.append(note)
    return updated


def run_phase1(config: RunConfig) -> dict[str, object]:
    """Ejecuta la Fase 1 completa y guarda all_published_tenders.json + reconciliation_report.json."""
    target_str = config.target_date_str
    prev_day_str = (config.target_date - timedelta(days=1)).isoformat()

    with SequentialHttpClient(raw_dir=config.raw_dir) as client:
        raw_643, stats_643 = ingest_atom_feed(
            client,
            root_url=PLACSP_643_URL,
            source="placsp_643",
            target_date=config.target_date,
            tz_name=config.tz_name,
        )
        raw_1044, stats_1044 = ingest_atom_feed(
            client,
            root_url=PLACSP_1044_URL,
            source="placsp_1044",
            target_date=config.target_date,
            tz_name=config.tz_name,
        )
        cat_tenders, stats_cat = fetch_catalunya_socrata(
            client,
            target_date=config.target_date,
        )
        raw_madrid, stats_madrid = fetch_madrid_atom(
            client,
            target_date=config.target_date,
            tz_name=config.tz_name,
        )
        nav_tenders, stats_nav = fetch_navarra_ckan(
            client,
            target_date=config.target_date,
        )

    exclusions_by_reason: dict[str, int] = {}
    doue_edge_cases: list[dict[str, str | None]] = []

    def filter_atom_records(records: dict[str, TenderRecord]) -> list[TenderRecord]:
        kept: list[TenderRecord] = []
        for rec in records.values():
            reason = _exclusion_reason(rec)
            if reason:
                exclusions_by_reason[reason] = exclusions_by_reason.get(reason, 0) + 1
                continue
            if rec.first_cn_date == target_str:
                kept.append(rec)
            elif rec.first_perfil_cn_date == target_str and rec.first_cn_date == prev_day_str:
                doue_edge_cases.append(
                    {
                        "expediente": rec.expediente,
                        "source": rec.source,
                        "region": rec.region,
                        "first_cn_date": rec.first_cn_date,
                        "first_perfil_cn_date": rec.first_perfil_cn_date,
                        "title": rec.title,
                    }
                )
        return kept

    kept_643 = filter_atom_records(raw_643)
    kept_1044 = filter_atom_records(raw_1044)
    kept_madrid = filter_atom_records(raw_madrid)

    # Indexar 643 + 1044 por expediente normalizado
    by_exp: dict[str, TenderRecord] = {}
    for rec in kept_643:
        by_exp[_norm_exp(rec.expediente)] = rec

    dup_643_1044 = 0
    for rec in kept_1044:
        key = _norm_exp(rec.expediente)
        if key in by_exp:
            dup_643_1044 += 1
            by_exp[key] = _merge_enrichment(by_exp[key], rec, "merged_with_1044")
        else:
            by_exp[key] = rec

    # Conciliación autonómica sobre 1044/643
    reconcile_stats = {
        "catalunya_enriched": 0,
        "catalunya_added": 0,
        "madrid_enriched": 0,
        "madrid_added": 0,
        "navarra_enriched": 0,
        "navarra_added": 0,
        "placsp_643_1044_overlap": dup_643_1044,
    }

    for rec in cat_tenders:
        key = _norm_exp(rec.expediente)
        if key in by_exp:
            by_exp[key] = _merge_enrichment(by_exp[key], rec, "enriched_from_catalunya_socrata")
            reconcile_stats["catalunya_enriched"] += 1
        else:
            by_exp[key] = rec
            reconcile_stats["catalunya_added"] += 1

    for rec in kept_madrid:
        key = _norm_exp(rec.expediente)
        if key in by_exp:
            by_exp[key] = _merge_enrichment(by_exp[key], rec, "enriched_from_madrid_atom")
            reconcile_stats["madrid_enriched"] += 1
        else:
            by_exp[key] = rec
            reconcile_stats["madrid_added"] += 1

    for rec in nav_tenders:
        key = _norm_exp(rec.expediente)
        if key in by_exp:
            by_exp[key] = _merge_enrichment(by_exp[key], rec, "enriched_from_navarra_ckan")
            reconcile_stats["navarra_enriched"] += 1
        else:
            by_exp[key] = rec
            reconcile_stats["navarra_added"] += 1

    all_tenders = sorted(by_exp.values(), key=lambda t: (t.region, t.expediente))

    by_region: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for t in all_tenders:
        by_region[t.region] = by_region.get(t.region, 0) + 1
        by_source[t.source] = by_source.get(t.source, 0) + 1

    config.processed_dir.mkdir(parents=True, exist_ok=True)
    tenders_path = config.processed_dir / "all_published_tenders.json"
    report_path = config.processed_dir / "reconciliation_report.json"

    tenders_path.write_text(
        json.dumps([t.model_dump(mode="json") for t in all_tenders], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    report = {
        "target_date": target_str,
        "tz": config.tz_name,
        "total_tenders": len(all_tenders),
        "by_region": by_region,
        "by_source": by_source,
        "feeds": {
            "placsp_643": asdict(stats_643),
            "placsp_1044": asdict(stats_1044),
            "madrid_atom": asdict(stats_madrid),
            "catalunya_socrata": asdict(stats_cat),
            "navarra_ckan": asdict(stats_nav),
        },
        "kept_before_reconciliation": {
            "placsp_643": len(kept_643),
            "placsp_1044": len(kept_1044),
            "madrid_atom": len(kept_madrid),
            "catalunya_socrata": len(cat_tenders),
            "navarra_ckan": len(nav_tenders),
        },
        "exclusions_by_reason": exclusions_by_reason,
        "reconciliation": reconcile_stats,
        "doue_edge_cases": doue_edge_cases,
    }

    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return report
