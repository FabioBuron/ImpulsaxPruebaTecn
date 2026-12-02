"""Fase 4: Validación matemática/documental y generación de entregables en castellano."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from licitaciones.config import RunConfig
from licitaciones.models import FinalTenderAnalysis, ValidationSummary


def _fmt_eur(val: float | None) -> str:
    if val is None:
        return "No consta en pliegos"
    s = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def validate_tender_analysis(
    item: FinalTenderAnalysis, max_budget: float
) -> ValidationSummary:
    """Valida suma de baremo, coherencia de IVA, límite presupuestario y citas."""
    errors: list[str] = []
    warnings: list[str] = []

    baremo_sum = round(sum(c.puntos for c in item.baremo.criterios), 4)
    if item.incluida_en_informe_final:
        baremo_ok = abs(baremo_sum - item.baremo.puntuacion_maxima_declarada) <= 0.01
        if not baremo_ok:
            errors.append(
                f"[{item.candidate_id}] Suma de baremo ({baremo_sum}) != "
                f"puntuación máxima declarada ({item.baremo.puntuacion_maxima_declarada})"
            )
    else:
        baremo_ok = True
        if not (item.motivo_exclusion_post_ppt or "").strip():
            errors.append(
                f"[{item.candidate_id}] Excluida post-PPT sin motivo_exclusion_post_ppt"
            )

    expected_con_iva = item.cuanto_pagan.pbl_sin_iva * (
        1.0 + item.cuanto_pagan.tipo_iva_pct / 100.0
    )
    vat_ok = abs(expected_con_iva - item.cuanto_pagan.pbl_con_iva) <= 0.10
    if not vat_ok:
        errors.append(
            f"[{item.candidate_id}] Incoherencia IVA: {item.cuanto_pagan.pbl_sin_iva} * "
            f"(1 + {item.cuanto_pagan.tipo_iva_pct}%) = {expected_con_iva:.2f} != "
            f"{item.cuanto_pagan.pbl_con_iva:.2f}"
        )

    budget_ok = item.cuanto_pagan.pbl_sin_iva < max_budget
    if not budget_ok:
        errors.append(
            f"[{item.candidate_id}] PBL sin IVA ({item.cuanto_pagan.pbl_sin_iva}) >= "
            f"límite ({max_budget})"
        )

    expected_aviso = item.cuanto_pagan.pbl_con_iva >= max_budget
    aviso_70k_con_iva_ok = item.aviso_supera_70k_con_iva == expected_aviso
    if not aviso_70k_con_iva_ok:
        errors.append(
            f"[{item.candidate_id}] aviso_supera_70k_con_iva={item.aviso_supera_70k_con_iva} "
            f"no coincide con pbl_con_iva={item.cuanto_pagan.pbl_con_iva} >= {max_budget}"
        )

    if item.incluida_en_informe_final:
        citations_ok = (
            bool(item.que_piden.citas)
            and bool(item.cuanto_pagan.citas)
            and bool(item.baremo.citas)
            and bool(item.cierre.citas)
            and all(bool(c.cita.strip()) for c in item.baremo.criterios)
        )
        if not citations_ok:
            errors.append(
                f"[{item.candidate_id}] Faltan citas documentales obligatorias en alguno de los 4 bloques o criterios"
            )
    else:
        citations_ok = bool(item.que_piden.citas) and bool(item.cuanto_pagan.citas)
        if not citations_ok:
            errors.append(
                f"[{item.candidate_id}] Faltan citas documentales en la exclusión post-PPT"
            )

    if item.aviso_supera_70k_con_iva:
        warnings.append(
            f"PBL sin IVA < {max_budget:,.2f} €, pero PBL con IVA >= {max_budget:,.2f} €"
        )

    return ValidationSummary(
        passed=not errors,
        baremo_sum=baremo_sum,
        baremo_ok=baremo_ok,
        vat_ok=vat_ok,
        budget_ok=budget_ok,
        aviso_70k_con_iva_ok=aviso_70k_con_iva_ok,
        citations_ok=citations_ok,
        errors=errors,
        warnings=warnings,
    )


def render_markdown_report(
    cfg: RunConfig, items: list[FinalTenderAnalysis]
) -> str:
    """Genera el informe Markdown limpio en castellano listo para exportar a PDF."""
    included = [x for x in items if x.incluida_en_informe_final]
    excluded = [x for x in items if not x.incluida_en_informe_final]

    lines: list[str] = [
        f"# Informe de Licitaciones Públicas — {cfg.target_date_str}",
        "",
        f"- **Ámbito temático**: `{cfg.topic}`",
        f"- **Límite presupuestario**: PBL sin IVA `< {_fmt_eur(cfg.max_budget)}`",
        f"- **Licitaciones finales incluidas**: {len(included)}",
        f"- **Exclusiones documentadas tras lectura de PPT**: {len(excluded)}",
        "",
        "## Nota Metodológica",
        "",
        "1. **Fuentes estructuradas**: descubrimiento y conciliación mediante feeds oficiales "
        "(`PLACSP 643`, `PLACSP 1044`, `Cataluña Socrata/PSCP`, `Madrid Atom`, `Navarra CKAN`) "
        "aplicando la regla estricta de primera publicación de anuncio de licitación (`DOC_CN`) "
        f"en `{cfg.target_date_str}` (`{cfg.tz_name}`).",
        "2. **Exclusiones legales del universo**: se excluyen de forma sistemática los **contratos menores**, "
        "encargos a medios propios, consultas preliminares de mercado y anuncios previos sin licitación (`PRE`).",
        "3. **Gate Humano y análisis documental**: tras la auditoría humana de Fase 2, se descargaron y extrajeron "
        "los pliegos oficiales (PCAP, PPT, Cuadros de Características y anexos). Toda información numérica, "
        "fórmula de precio y umbral de baja temeraria procede literalmente de los pliegos con cita exacta de documento, "
        "página y cláusula.",
    ]

    note_idx = 4
    for item in items:
        if item.decision_ppt_nota:
            lines.append(
                f"{note_idx}. **Decisión sobre `{item.expediente}`**: {item.decision_ppt_nota}"
            )
            note_idx += 1

    lines.extend(
        [
            "",
            "---",
            "",
            "## Tabla Resumen Ejecutiva",
            "",
            "| # | Expediente | Lote / Título | Órgano de contratación | CCAA / Plataforma | Estado | PBL sin IVA | PBL con IVA | VEC | Cierre (`Europe/Madrid`) | Aviso | Enlace |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- |",
        ]
    )

    for idx, item in enumerate(included, start=1):
        titulo_col = (
            f"**Lote {item.lote_id}**: {item.lote_titulo} ({item.titulo_castellano})"
            if item.lote_id
            else item.titulo_castellano
        )
        aviso_col = "⚠️ >70k con IVA" if item.aviso_supera_70k_con_iva else "—"
        link_col = f"[Ver]({item.enlace_directo})" if item.enlace_directo else "—"
        lines.append(
            f"| {idx} | `{item.expediente}` | {titulo_col} | {item.organo_contratacion} | "
            f"{item.ccaa_plataforma} | {item.estado} | {_fmt_eur(item.cuanto_pagan.pbl_sin_iva)} | "
            f"{_fmt_eur(item.cuanto_pagan.pbl_con_iva)} | {_fmt_eur(item.cuanto_pagan.vec)} | "
            f"{item.cierre.fecha_hora_cierre} | {aviso_col} | {link_col} |"
        )

    if excluded:
        lines.extend(
            [
                "",
                "---",
                "",
                "## Exclusiones Documentadas Post-PPT",
                "",
                "| Expediente | Título | Órgano de contratación | PBL sin IVA | Motivo de exclusión post-PPT |",
                "| :--- | :--- | :--- | ---: | :--- |",
            ]
        )
        for item in excluded:
            lines.append(
                f"| `{item.expediente}` | {item.titulo_castellano} | {item.organo_contratacion} | "
                f"{_fmt_eur(item.cuanto_pagan.pbl_sin_iva)} | {item.motivo_exclusion_post_ppt or ''} |"
            )

    lines.extend(["", "---", "", "## Fichas Detalladas (4 Bloques)", ""])

    for idx, item in enumerate(included, start=1):
        heading = (
            f"### {idx}. `{item.expediente}` — Lote {item.lote_id}: {item.lote_titulo}"
            if item.lote_id
            else f"### {idx}. `{item.expediente}` — {item.titulo_castellano}"
        )
        lines.extend(
            [
                heading,
                "",
                f"- **Expediente**: `{item.expediente}`",
                f"- **Órgano de contratación**: {item.organo_contratacion}",
                f"- **Título (castellano)**: {item.titulo_castellano}",
                f"- **Título original**: {item.titulo_original}",
                f"- **CCAA / Plataforma**: {item.ccaa_plataforma} | **Estado**: {item.estado}",
                f"- **Enlace directo**: [{item.enlace_directo}]({item.enlace_directo})",
            ]
        )
        if item.aviso_supera_70k_con_iva:
            lines.append(
                "- **Aviso presupuestario**: ⚠️ `PBL sin IVA < 70.000,00 €`, pero **`PBL con IVA >= 70.000,00 €`**."
            )
        if item.decision_ppt_nota:
            lines.append(f"- **Nota técnica PPT**: {item.decision_ppt_nota}")

        lines.extend(
            [
                "",
                "#### 1. Qué piden",
                item.que_piden.resumen_objeto,
                "",
            ]
        )
        for task in item.que_piden.trabajos_concretos:
            lines.append(f"- {task}")
        lines.append(f"- *Fuentes*: {'; '.join(item.que_piden.citas)}")

        lines.extend(
            [
                "",
                "#### 2. Cuánto pagan",
                f"- **PBL sin IVA**: {_fmt_eur(item.cuanto_pagan.pbl_sin_iva)}",
                f"- **IVA ({item.cuanto_pagan.tipo_iva_pct:.0f}%) / PBL con IVA**: {_fmt_eur(item.cuanto_pagan.pbl_con_iva)}",
                f"- **Valor Estimado del Contrato (VEC)**: {_fmt_eur(item.cuanto_pagan.vec)}",
                f"- **Duración**: {item.cuanto_pagan.duracion}",
                f"- **Prórrogas**: {item.cuanto_pagan.prorrogas}",
                f"- **Forma de pago**: {item.cuanto_pagan.forma_pago}",
                f"- *Fuentes*: {'; '.join(item.cuanto_pagan.citas)}",
                "",
                "#### 3. Baremo",
                f"- **Puntuación máxima total**: {item.baremo.puntuacion_maxima_declarada:.2f} puntos "
                f"(suma verificada: {item.validation.baremo_sum if item.validation else 0.0:.2f})",
                "",
                "| Criterio | Tipo | Puntos | Cómo se calcula | Cita |",
                "| :--- | :--- | ---: | :--- | :--- |",
            ]
        )
        tipo_labels = {
            "automatico": "Automático / Fórmula",
            "juicio_valor": "Juicio de valor",
            "otro": "Otro",
        }
        for crit in item.baremo.criterios:
            tipo_lbl = tipo_labels.get(crit.tipo, crit.tipo)
            lines.append(
                f"| {crit.criterio} | {tipo_lbl} | {crit.puntos:.2f} | {crit.como_se_calcula} | {crit.cita} |"
            )

        lines.extend(
            [
                "",
                f"- **Fórmula matemática del precio**: {item.baremo.formula_precio_literal}",
                f"- **Criterio de anormalidad / baja temeraria**: {item.baremo.criterio_anormalidad_baja_temeraria}",
                f"- *Fuentes*: {'; '.join(item.baremo.citas)}",
                "",
                "#### 4. Cierre",
                f"- **Fecha y hora límite**: {item.cierre.fecha_hora_cierre}",
                f"- **Medio / lugar de presentación**: {item.cierre.medio_presentacion}",
                f"- *Fuentes*: {'; '.join(item.cierre.citas)}",
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def write_executive_csv(path: Path, items: list[FinalTenderAnalysis]) -> None:
    """Escribe la tabla resumen ejecutiva en CSV (UTF-8 con BOM)."""
    included = [x for x in items if x.incluida_en_informe_final]
    fieldnames = [
        "expediente",
        "lote_id",
        "lote_titulo",
        "titulo_castellano",
        "titulo_original",
        "organo_contratacion",
        "ccaa_plataforma",
        "estado",
        "pbl_sin_iva",
        "tipo_iva_pct",
        "pbl_con_iva",
        "vec",
        "aviso_supera_70k_con_iva",
        "duracion",
        "prorrogas",
        "fecha_hora_cierre",
        "medio_presentacion",
        "enlace_directo",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for item in included:
            writer.writerow(
                {
                    "expediente": item.expediente,
                    "lote_id": item.lote_id or "",
                    "lote_titulo": item.lote_titulo or "",
                    "titulo_castellano": item.titulo_castellano,
                    "titulo_original": item.titulo_original,
                    "organo_contratacion": item.organo_contratacion,
                    "ccaa_plataforma": item.ccaa_plataforma,
                    "estado": item.estado,
                    "pbl_sin_iva": f"{item.cuanto_pagan.pbl_sin_iva:.2f}",
                    "tipo_iva_pct": f"{item.cuanto_pagan.tipo_iva_pct:.0f}",
                    "pbl_con_iva": f"{item.cuanto_pagan.pbl_con_iva:.2f}",
                    "vec": f"{item.cuanto_pagan.vec:.2f}" if item.cuanto_pagan.vec is not None else "",
                    "aviso_supera_70k_con_iva": "SI" if item.aviso_supera_70k_con_iva else "NO",
                    "duracion": item.cuanto_pagan.duracion,
                    "prorrogas": item.cuanto_pagan.prorrogas,
                    "fecha_hora_cierre": item.cierre.fecha_hora_cierre,
                    "medio_presentacion": item.cierre.medio_presentacion,
                    "enlace_directo": item.enlace_directo,
                }
            )


def run_phase4(cfg: RunConfig) -> dict[str, Any]:
    """Valida `phase4_extractions.json` y genera los entregables en `output/<date>/`."""
    approved_path = cfg.processed_dir / "phase3_approved.json"
    if not approved_path.exists():
        raise PermissionError(
            f"Gate Humano obligatorio: no existe {approved_path}. Ejecuta Fase 3 con `--approved` primero."
        )

    extractions_path = cfg.processed_dir / "phase4_extractions.json"
    if not extractions_path.exists():
        raise FileNotFoundError(
            f"No existe {extractions_path} con las extracciones estructuradas de los pliegos."
        )

    raw_items = json.loads(extractions_path.read_text(encoding="utf-8"))
    validated_items: list[FinalTenderAnalysis] = []
    all_errors: list[str] = []

    for raw in raw_items:
        item = FinalTenderAnalysis.model_validate(raw)
        v = validate_tender_analysis(item, cfg.max_budget)
        if not v.passed:
            all_errors.extend(v.errors)
        validated_items.append(item.model_copy(update={"validation": v}))

    if all_errors:
        raise ValueError("Errores de validación en Fase 4:\n- " + "\n- ".join(all_errors))

    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    md_path = cfg.output_dir / f"informe_licitaciones_{cfg.target_date_str}.md"
    json_path = cfg.output_dir / f"licitaciones_{cfg.target_date_str}.json"
    csv_path = cfg.output_dir / f"licitaciones_{cfg.target_date_str}.csv"

    md_path.write_text(render_markdown_report(cfg, validated_items), encoding="utf-8")
    json_path.write_text(
        json.dumps(
            [x.model_dump(mode="json") for x in validated_items],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_executive_csv(csv_path, validated_items)

    return {
        "date": cfg.target_date_str,
        "total_analyzed": len(validated_items),
        "included_count": sum(1 for x in validated_items if x.incluida_en_informe_final),
        "excluded_post_ppt_count": sum(1 for x in validated_items if not x.incluida_en_informe_final),
        "validation_passed": True,
        "outputs": {
            "markdown": str(md_path),
            "json": str(json_path),
            "csv": str(csv_path),
        },
    }
