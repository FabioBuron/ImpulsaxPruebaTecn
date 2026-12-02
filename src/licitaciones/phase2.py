"""Fase 2: Expansión por lotes, anomalías XML, corte presupuestario, fronteras temáticas y gate humano."""

from __future__ import annotations

import json
import re
from pathlib import Path

from licitaciones.config import RunConfig
from licitaciones.models import AuditCandidate, TenderRecord

# Prefijos CPV tecnológicos
TECH_CPV_PREFIXES = ("72", "48", "73")
CONDITIONAL_CPV_PREFIXES = ("302",)

# \bIA\b estrictamente en mayúsculas para evitar falsos positivos (p.ej. "sanitaria", "secretaria")
IA_ACRONYM_RE = re.compile(r"\bIA\b")

# Patrones multilingües (es, ca, eu, gl, en) con límites de palabra
TECH_KEYWORD_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("software", re.compile(r"\b(?:software|programari)\b", re.IGNORECASE)),
    (
        "web_dev",
        re.compile(
            r"\b(?:desarrollo\s+web|desenvolupament\s+web|desenvolvemento\s+web|"
            r"garapen\s+web|portal\s+web|p[aá]gina\s+web|sitio\s+web|llocs?\s+web|"
            r"botigues?\s+en\s+l[ií]nia|tiendas?\s+online|comercio\s+electr[oó]nico|"
            r"entorn[o]?\s+digital|webgune(?:a|ak)?|weborri(?:a|ak)?|intranet|extranet)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "apps",
        re.compile(
            r"\b(?:aplicaci[oó]n(?:es)?\s+(?:web|m[oó]vil(?:es)?|inform[aá]tica(?:s)?)|"
            r"aplicacions?\s+(?:web|m[oò]bils?|inform[aà]tiques?)|"
            r"app\s+m[oó]vil|apps?\s+m[oó]viles?|desarrollo\s+de\s+aplicaciones)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "plataforma_sede",
        re.compile(
            r"\b(?:plataforma\s+digital|plataforma\s+tecnol[oó]gica|"
            r"plataforma\s+para\s+la\s+gesti[oó]n|plataforma\s+de\s+gesti[oó]n|plataforma\s+virtual|"
            r"sede\s+electr[oó]nica|seu\s+electr[oò]nica|egoitza\s+elektronikoa?|"
            r"administraci[oó]n\s+electr[oó]nica)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ia_ml_llm",
        re.compile(
            r"\b(?:inteligencia\s+artificial|intel[·l]ig[eè]ncia\s+artificial|"
            r"intelixencia\s+artificial|adimen\s+artifizial(?:a)?|artificial\s+intelligence|"
            r"machine\s+learning|deep\s+learning|llm|chatbot|xatbot|asistente\s+virtual|"
            r"automatizaci[oó]n|automatitzaci[oó]|rpa)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "datos_analitica",
        re.compile(
            r"\b(?:anal[ií]tica(?:\s+de\s+(?:datos|rendiment|rendimiento|web))?|big\s+data|"
            r"business\s+intelligence|power\s+bi|cuadro\s+de\s+mandos?|data\s+warehouse|"
            r"lago\s+de\s+datos|espacio\s+de\s+datos)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "mantenimiento_sw",
        re.compile(
            r"\b(?:mantenimiento\s+(?:evolutivo|correctivo|adaptativo)|"
            r"manteniment\s+(?:evolutiu|correctiu)|"
            r"mantenimiento\s+de\s+(?:aplicaciones|software|la\s+web|portales?)|"
            r"desarrollo\s+e\s+implantaci[oó]n|implantaci[oó]n\s+(?:de\s+)?(?:erp|crm|cms))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sistemas_cms_erp",
        re.compile(
            r"\b(?:cms|erp|crm|ciberseguridad|microservicios|devops)\b",
            re.IGNORECASE,
        ),
    ),
]

# Exclusiones temáticas estrictas
PURE_LICENSE_RE = re.compile(
    r"\b(?:microsoft\s*365|office\s*365|adobe|antivirus|autocad|"
    r"autodesk|chemdraw|bimcollab|ca-plex|red\s*hat|redhat|a3nnuva|glpi|invox|"
    r"renovaci[oó]n\s+(?:de\s+)?(?:soporte\s+y\s+mantenimiento\s+de\s+)?(?:\d+\s+)?licencias?|"
    r"renovar\s+(?:per\s+un\s+any\s+m[eé]s\s+)?(?:la\s+subscripci[oó]\s+de\s+les\s+)?llic[eè]nc(?:ia|ies)|"
    r"suministro\s+(?:final\s+)?de\s+(?:la\s+|las\s+)?licencias?|"
    r"adquisici[oó]n\s+de\s+(?:\w+\s+)?licencias?|"
    r"licencias?\s+(?:de\s+uso|perpetuas?|de\s+ebooks?)|"
    r"subscripci[oó]\s+(?:de\s+les\s+|de\s+)?llic[eè]nc(?:ia|ies)|"
    r"suscripci[oó]n\s+(?:anual|de\s+licencias?)|"
    r"suscripciones?\s+del\s+software\s+comercial|"
    r"modalidad\s+saas)\b",
    re.IGNORECASE,
)
CUSTOMIZATION_OVERRIDE_RE = re.compile(
    r"\b(?:desarrollo\s+(?:de\s+)?(?:software|web|aplicaciones?|plataformas?|sistemas?|herramientas?|soluciones?|t[eé]cnico|evolutivo)|"
    r"desenvolupament\s+(?:de\s+)?(?:software|programari|web|aplicacions?)|"
    r"personalizaci[oó]n|personalitzaci[oó]|"
    r"implantaci[oó]n|implantaci[oó]|integraci[oó]n|integraci[oó]|"
    r"parametrizaci[oó]n|a\s+medida|evolutivo|evolutiu)\b",
    re.IGNORECASE,
)
PURE_HARDWARE_RE = re.compile(
    r"\b(?:suministro\s+(?:e\s+instalaci[oó]n\s+)?(?:del\s+sistema\s+de\s+|de\s+)?"
    r"(?:ordenadores|port[aá]tiles|equipos\s+inform[aá]ticos|"
    r"impresoras|servidores|monitores|tablets|hardware|material\s+inform[aá]tico|megafon[ií]a)|"
    r"sistema\s+de\s+megafon[ií]a|equipamiento\s+inform[aá]tico|soporte\s+microinform[aá]tico|"
    r"mantenimiento\s+de\s+(?:impresoras|fotocopiadoras|equipos\s+multifunci[oó]n)|"
    r"t[oó]ner|cartuchos|"
    r"librer[ií]as?\s+de\s+cintas|hpe\s+simplivity|huawei|mitel)\b",
    re.IGNORECASE,
)
PURE_TELECOM_RE = re.compile(
    r"\b(?:fibra\s+[oó]ptica|l[ií]nea\s+internet(?:\s+fibra)?|telefon[ií]a\s+(?:m[oó]vil|fija)|"
    r"servicios?\s+de\s+telecomunicaciones?|conectividad\s+de\s+red|"
    r"acceso\s+a\s+internet|centralita\s+telef[oó]nica|radioenlace|"
    r"firewall\s+protecci[oó]n\s+de\s+red)\b",
    re.IGNORECASE,
)
PURE_COMM_MARKETING_TEXT_RE = re.compile(r"\b(?:comunicaci[oó]n|difusi[oó]n)\b", re.IGNORECASE)
COMM_TECH_OVERRIDE_RE = re.compile(
    r"\b(?:anal[ií]tica|software|desarrollo\s+web|programari)\b",
    re.IGNORECASE,
)


def match_tech_prefilter(
    title: str,
    lot_title: str | None,
    cpv_codes: list[str],
) -> tuple[bool, list[str]]:
    """Evalúa el prefiltro de alto recall multilingüe (CPV OR regex con límites de palabra)."""
    text = f"{title} {lot_title or ''}".strip()
    reasons: list[str] = []

    kw_hits: list[str] = []
    if IA_ACRONYM_RE.search(text):
        kw_hits.append("kw:IA")
    for name, pattern in TECH_KEYWORD_PATTERNS:
        if pattern.search(text):
            kw_hits.append(f"kw:{name}")

    cpv_hits = [c for c in cpv_codes if c.startswith(TECH_CPV_PREFIXES)]
    cond_cpv_hits = [c for c in cpv_codes if c.startswith(CONDITIONAL_CPV_PREFIXES)]

    if cpv_hits:
        reasons.append(f"CPV:{','.join(cpv_hits)}")
    if cond_cpv_hits and kw_hits:
        reasons.append(f"CPV302+kw:{','.join(cond_cpv_hits)}")
    reasons.extend(kw_hits)

    matched = bool(cpv_hits or kw_hits)
    return matched, reasons


def classify_thematic_exclusion(
    title: str,
    lot_title: str | None,
    cpv_codes: list[str],
    match_reasons: list[str],
) -> str | None:
    """Aplica las fronteras temáticas estrictas de web-software-ia. Devuelve motivo en español o None."""
    text = f"{title} {lot_title or ''}".strip()

    if PURE_HARDWARE_RE.search(text) and not CUSTOMIZATION_OVERRIDE_RE.search(text):
        return "Exclusión temática: hardware puro o soporte microinformático físico"

    if PURE_TELECOM_RE.search(text) and not CUSTOMIZATION_OVERRIDE_RE.search(text):
        return "Exclusión temática: telecomunicaciones o conectividad pura"

    if PURE_LICENSE_RE.search(text) and not CUSTOMIZATION_OVERRIDE_RE.search(text):
        return "Exclusión temática: compra o renovación pura de licencias comerciales estándar"

    # CPV 73* (I+D) sin palabras clave de software/datos/IA
    has_73 = any(c.startswith("73") for c in cpv_codes)
    has_72_or_48 = any(c.startswith(("72", "48")) for c in cpv_codes)
    has_kw = any(r.startswith("kw:") for r in match_reasons)
    if has_73 and not has_72_or_48 and not has_kw:
        return "Exclusión temática: I+D (CPV 73*) ajeno a software, datos o IA"

    # CPV 7934* (comunicación/publicidad) con entorno digital accesorio, sin analítica/software/IA
    has_7934 = any(c.startswith("7934") for c in cpv_codes)
    if (
        has_7934
        and not has_72_or_48
        and PURE_COMM_MARKETING_TEXT_RE.search(text)
        and not (COMM_TECH_OVERRIDE_RE.search(text) or IA_ACRONYM_RE.search(text))
    ):
        return "Exclusión temática: comunicación/marketing (CPV 7934*) con gestión de entorno digital accesoria"

    return None


def _expand_tender_to_candidates(tender: TenderRecord) -> list[AuditCandidate]:
    if not tender.lots:
        return [
            AuditCandidate(
                candidate_id=tender.atom_id,
                atom_id=tender.atom_id,
                expediente=tender.expediente,
                title=tender.title,
                organo_contratacion=tender.organo_contratacion,
                region=tender.region,
                source=tender.source,
                status_code=tender.status_code,
                pbl_sin_iva=tender.pbl_sin_iva,
                pbl_con_iva=tender.pbl_con_iva,
                vec=tender.vec,
                cpv_codes=list(tender.cpv_codes),
                link=tender.link,
                url_json_licitacio=tender.url_json_licitacio,
                documents=list(tender.documents),
                is_cancelled_or_withdrawn=tender.is_cancelled_or_withdrawn,
                first_cn_date=tender.first_cn_date,
                deadline_date=tender.deadline_date,
                deadline_time=tender.deadline_time,
            )
        ]

    # Lote único ficticio sin presupuesto propio (p. ej. Galicia L0): hereda datos del expediente
    if len(tender.lots) == 1 and tender.lots[0].pbl_sin_iva is None and tender.pbl_sin_iva is not None:
        lot = tender.lots[0]
        merged_cpvs = list(dict.fromkeys(list(lot.cpv_codes) + list(tender.cpv_codes)))
        return [
            AuditCandidate(
                candidate_id=f"{tender.atom_id}#lot-{lot.lot_id}",
                atom_id=tender.atom_id,
                expediente=tender.expediente,
                title=tender.title,
                organo_contratacion=tender.organo_contratacion,
                region=tender.region,
                source=tender.source,
                status_code=tender.status_code,
                lot_id=lot.lot_id,
                lot_title=lot.title,
                pbl_sin_iva=tender.pbl_sin_iva,
                pbl_con_iva=tender.pbl_con_iva,
                vec=tender.vec,
                cpv_codes=merged_cpvs,
                link=tender.link,
                url_json_licitacio=tender.url_json_licitacio,
                documents=list(tender.documents),
                is_cancelled_or_withdrawn=tender.is_cancelled_or_withdrawn,
                first_cn_date=tender.first_cn_date,
                deadline_date=tender.deadline_date,
                deadline_time=tender.deadline_time,
            )
        ]

    candidates: list[AuditCandidate] = []
    for lot in tender.lots:
        lot_cpvs = list(lot.cpv_codes) if lot.cpv_codes else list(tender.cpv_codes)
        parent_pbl = (
            tender.pbl_sin_iva
            if (len(tender.lots) > 1 and lot.pbl_sin_iva is None and tender.pbl_sin_iva is not None)
            else None
        )
        candidates.append(
            AuditCandidate(
                candidate_id=f"{tender.atom_id}#lot-{lot.lot_id}",
                atom_id=tender.atom_id,
                expediente=tender.expediente,
                title=tender.title,
                organo_contratacion=tender.organo_contratacion,
                region=tender.region,
                source=tender.source,
                status_code=tender.status_code,
                lot_id=lot.lot_id,
                lot_title=lot.title,
                pbl_sin_iva=lot.pbl_sin_iva,
                pbl_con_iva=lot.pbl_con_iva,
                vec=lot.vec,
                parent_pbl_sin_iva=parent_pbl,
                cpv_codes=lot_cpvs,
                link=tender.link,
                url_json_licitacio=tender.url_json_licitacio,
                documents=list(tender.documents),
                is_cancelled_or_withdrawn=tender.is_cancelled_or_withdrawn,
                first_cn_date=tender.first_cn_date,
                deadline_date=tender.deadline_date,
                deadline_time=tender.deadline_time,
            )
        )
    return candidates


def evaluate_candidate(
    cand: AuditCandidate,
    *,
    max_budget: float,
    safety_budget_buffer: float,
) -> AuditCandidate:
    """Evalúa presupuesto, anomalía Galicia, flags y fronteras temáticas sobre un candidato."""
    flags: list[str] = []
    if cand.is_cancelled_or_withdrawn:
        flags.append("[ANULADA/DESISTIDA]")
    if cand.lot_id is not None and cand.lot_id not in {"0", "L0"}:
        flags.append(f"Lote {cand.lot_id}")

    # Anomalía Galicia: TaxExclusiveAmount ≈ 1.21 * EstimatedOverallContractAmount
    effective_pbl_sin_iva = cand.pbl_sin_iva
    if (
        cand.region == "Galicia"
        and cand.pbl_sin_iva is not None
        and cand.vec is not None
        and cand.vec > 0
    ):
        ratio = cand.pbl_sin_iva / cand.vec
        if 1.18 <= ratio <= 1.24:
            flags.append("Galicia: posible importe con IVA en XML")
            effective_pbl_sin_iva = cand.vec

    # Banda presupuestaria
    if effective_pbl_sin_iva is None:
        budget_band = "no_budget"
    elif effective_pbl_sin_iva < max_budget:
        budget_band = "within_budget"
        if cand.pbl_con_iva is not None and cand.pbl_con_iva >= max_budget:
            flags.append("⚠️ >70k con IVA")
        elif cand.pbl_con_iva is None and (effective_pbl_sin_iva * 1.21) >= max_budget:
            flags.append("⚠️ >70k con IVA")
    elif effective_pbl_sin_iva <= safety_budget_buffer:
        budget_band = "borderline_budget"
    else:
        budget_band = "over_budget"

    matched, match_reasons = match_tech_prefilter(cand.title, cand.lot_title, cand.cpv_codes)
    thematic_excl = (
        classify_thematic_exclusion(cand.title, cand.lot_title, cand.cpv_codes, match_reasons)
        if matched
        else None
    )

    if (
        budget_band == "no_budget"
        and matched
        and thematic_excl is None
        and cand.parent_pbl_sin_iva is not None
    ):
        flags.append(f"Presupuesto en expediente ({_fmt_eur(cand.parent_pbl_sin_iva)})")

    decision = "discarded"
    discard_reason: str | None = None

    if not matched:
        discard_reason = "No coincide con prefiltro tecnológico (CPV ni palabras clave)"
    elif thematic_excl is not None:
        discard_reason = thematic_excl
    elif budget_band == "within_budget":
        decision = "selected"
    elif budget_band == "borderline_budget":
        discard_reason = (
            f"Presupuesto en banda de margen ({_fmt_eur(effective_pbl_sin_iva)} sin IVA; "
            f"límite estricto < {_fmt_eur(max_budget)})"
        )
    elif budget_band == "over_budget":
        discard_reason = (
            f"Presupuesto superior al límite ({_fmt_eur(effective_pbl_sin_iva)} sin IVA >= {_fmt_eur(max_budget)})"
        )
    else:
        discard_reason = "Sin presupuesto PBL sin IVA en el feed estructurado"

    return cand.model_copy(
        update={
            "flags": flags,
            "tech_prefilter_match": matched,
            "tech_match_reasons": match_reasons,
            "budget_band": budget_band,
            "decision": decision,
            "discard_reason": discard_reason,
        }
    )


def _fmt_eur(val: float | None) -> str:
    if val is None:
        return "N/D"
    return f"{val:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _render_audit_markdown(
    *,
    config: RunConfig,
    total_tenders: int,
    total_candidates: int,
    selected: list[AuditCandidate],
    tech_discarded: list[AuditCandidate],
) -> str:
    lines: list[str] = [
        f"# Auditoría Fase 2 — Licitaciones ({config.target_date_str})",
        "",
        f"- **Ámbito**: `{config.topic}` | **Límite PBL sin IVA**: `< {_fmt_eur(config.max_budget)}` | **Margen auditoría**: `{_fmt_eur(config.safety_budget_buffer)}`",
        f"- **Expedientes Fase 1**: {total_tenders} | **Candidatos evaluados (con lotes)**: {total_candidates}",
        f"- **Seleccionadas (Tabla 1)**: {len(selected)} | **Descartadas tecnológicas (Tabla 2)**: {len(tech_discarded)}",
        "",
        "---",
        "",
        "## Tabla 1 — Candidatas Seleccionadas (Pendiente de aprobación para Fase 3)",
        "",
        "| # | Expediente | Lote / Título | Órgano | CCAA / Fuente | Estado | PBL sin IVA | PBL con IVA | VEC | Pliegos | Flags | Enlace |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- |",
    ]

    for idx, c in enumerate(selected, start=1):
        titulo = f"**{c.lot_title}** ({c.title})" if c.lot_title else c.title
        titulo_clean = titulo.replace("|", "\\|").replace("\n", " ")
        organo_clean = c.organo_contratacion.replace("|", "\\|").replace("\n", " ")
        if c.is_cancelled_or_withdrawn:
            estado_str = f"[ANULADA/DESISTIDA] ({c.status_code})" if c.status_code else "[ANULADA/DESISTIDA]"
        else:
            estado_str = c.status_code or "N/D"
        if c.documents:
            pliegos_str = f"Sí ({len(c.documents)} docs)"
        elif c.url_json_licitacio:
            pliegos_str = "Sí (JSON CAT)"
        else:
            pliegos_str = "No en XML"
        flags_str = ", ".join(c.flags) if c.flags else "—"
        link_md = f"[Ver]({c.link})" if c.link else "—"
        lines.append(
            f"| {idx} | `{c.expediente}` | {titulo_clean} | {organo_clean} | {c.region} (`{c.source}`) | "
            f"{estado_str} | {_fmt_eur(c.pbl_sin_iva)} | {_fmt_eur(c.pbl_con_iva)} | {_fmt_eur(c.vec)} | "
            f"{pliegos_str} | {flags_str} | {link_md} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## Tabla 2 — Descartadas Tecnológicas (Auditoría de Descartes y Banda 70k–85k / Sin Importe)",
            "",
            "| # | Expediente | Lote / Título | CCAA | Banda | PBL sin IVA | Motivo exacto de descarte |",
            "| :--- | :--- | :--- | :--- | :--- | ---: | :--- |",
        ]
    )

    for idx, c in enumerate(tech_discarded, start=1):
        titulo = f"**{c.lot_title}** ({c.title})" if c.lot_title else c.title
        titulo_clean = titulo.replace("|", "\\|").replace("\n", " ")
        reason_clean = (c.discard_reason or "").replace("|", "\\|")
        lines.append(
            f"| {idx} | `{c.expediente}` | {titulo_clean} | {c.region} | `{c.budget_band}` | "
            f"{_fmt_eur(c.pbl_sin_iva)} | {reason_clean} |"
        )

    lines.extend(
        [
            "",
            "> **GATE HUMANO OBLIGATORIO**: Revisa ambas tablas antes de autorizar la descarga de pliegos (Fase 3).",
            "",
        ]
    )
    return "\n".join(lines)


def run_phase2(config: RunConfig) -> dict[str, object]:
    """Ejecuta la Fase 2 sobre all_published_tenders.json y genera salidas de auditoría."""
    in_path = config.processed_dir / "all_published_tenders.json"
    if not in_path.exists():
        raise FileNotFoundError(
            f"No existe {in_path}. Ejecuta primero `licitaciones phase1 --date {config.target_date_str}`."
        )

    raw_list = json.loads(in_path.read_text(encoding="utf-8"))
    tenders = [TenderRecord.model_validate(item) for item in raw_list]

    candidates: list[AuditCandidate] = []
    for t in tenders:
        for c in _expand_tender_to_candidates(t):
            candidates.append(
                evaluate_candidate(
                    c,
                    max_budget=config.max_budget,
                    safety_budget_buffer=config.safety_budget_buffer,
                )
            )

    selected = [c for c in candidates if c.decision == "selected"]
    # En phase2_discarded_audit.json incluimos todas las tecnológicas descartadas,
    # ordenando primero las < 70k (exclusión temática), luego borderline (70k-85k), sin importe y > 85k.
    band_order = {
        "within_budget": 0,
        "borderline_budget": 1,
        "no_budget": 2,
        "over_budget": 3,
    }
    tech_discarded = sorted(
        [c for c in candidates if c.decision == "discarded" and c.tech_prefilter_match],
        key=lambda c: (band_order.get(c.budget_band, 9), c.pbl_sin_iva or 0.0, c.expediente),
    )

    selected_path = config.processed_dir / "phase2_selected.json"
    discarded_path = config.processed_dir / "phase2_discarded_audit.json"
    audit_md_path = config.processed_dir / "phase2_audit_tables.md"

    selected_path.write_text(
        json.dumps([c.model_dump(mode="json") for c in selected], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    discarded_path.write_text(
        json.dumps([c.model_dump(mode="json") for c in tech_discarded], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    audit_md = _render_audit_markdown(
        config=config,
        total_tenders=len(tenders),
        total_candidates=len(candidates),
        selected=selected,
        tech_discarded=tech_discarded,
    )
    audit_md_path.write_text(audit_md, encoding="utf-8")

    return {
        "target_date": config.target_date_str,
        "total_tenders": len(tenders),
        "total_candidates": len(candidates),
        "selected_count": len(selected),
        "tech_discarded_count": len(tech_discarded),
        "audit_tables_path": str(audit_md_path),
    }
