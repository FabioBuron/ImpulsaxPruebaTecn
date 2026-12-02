"""Pruebas unitarias para Fase 3 (Cataluña, PDF escaneado, anti-CAPTCHA) y Fase 4 (validación y entregables)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import fitz  # pymupdf
import pytest

from licitaciones.config import RunConfig
from licitaciones.models import (
    AuditCandidate,
    BaremoBlock,
    BaremoCriterion,
    CierreBlock,
    CuantoPaganBlock,
    DocumentRef,
    FinalTenderAnalysis,
    QuePidenBlock,
)
from licitaciones.phase3 import (
    extract_pdf_document,
    is_galicia_captcha_blocked,
    parse_catalunya_licitacio_json,
    resolve_approved_candidates,
)
from licitaciones.phase4 import (
    render_markdown_report,
    run_phase4,
    validate_tender_analysis,
    write_executive_csv,
)


def _sample_analysis(
    *,
    candidate_id: str = "cand-1",
    expediente: str = "EXP-001",
    pbl_sin_iva: float = 30000.0,
    pbl_con_iva: float = 36300.0,
    vec: float | None = 36000.0,
    aviso_70k: bool = False,
    incluida: bool = True,
    motivo_exclusion: str | None = None,
    baremo_puntos: float = 100.0,
    citas_ok: bool = True,
) -> FinalTenderAnalysis:
    criterios = (
        [
            BaremoCriterion(
                criterio="Precio",
                puntos=baremo_puntos,
                tipo="automatico",
                como_se_calcula="Fórmula proporcional",
                cita="PCAP.pdf, p. 10" if citas_ok else "",
            )
        ]
        if incluida
        else []
    )
    return FinalTenderAnalysis(
        candidate_id=candidate_id,
        expediente=expediente,
        organo_contratacion="Órgano de Prueba",
        titulo_castellano="Servicio de desarrollo web",
        titulo_original="Servei de desenvolupament web",
        enlace_directo="https://example.org/tender",
        estado="PUB",
        ccaa_plataforma="Cataluña (PSCP)",
        aviso_supera_70k_con_iva=aviso_70k,
        incluida_en_informe_final=incluida,
        motivo_exclusion_post_ppt=motivo_exclusion,
        que_piden=QuePidenBlock(
            resumen_objeto="Desarrollo de plataforma web.",
            trabajos_concretos=["Frontend", "Backend"],
            citas=["PPT.pdf, p. 1"] if citas_ok else [],
        ),
        cuanto_pagan=CuantoPaganBlock(
            pbl_sin_iva=pbl_sin_iva,
            tipo_iva_pct=21.0,
            pbl_con_iva=pbl_con_iva,
            vec=vec,
            duracion="1 año",
            prorrogas="No",
            forma_pago="Mensual",
            citas=["PCAP.pdf, p. 2"] if citas_ok else [],
        ),
        baremo=BaremoBlock(
            puntuacion_maxima_declarada=100.0,
            criterios=criterios,
            formula_precio_literal="P = 100 * (Om / Ov)",
            criterio_anormalidad_baja_temeraria="Art. 85 RGLCAP",
            citas=["PCAP.pdf, p. 10"] if citas_ok else [],
        ),
        cierre=CierreBlock(
            fecha_hora_cierre="2026-12-10 23:59:00 (Europe/Madrid)",
            medio_presentacion="Electrónica",
            citas=["PCAP.pdf, p. 12"] if citas_ok else [],
        ),
    )


def test_parse_catalunya_licitacio_json_dedup() -> None:
    existing = [
        DocumentRef(
            doc_type="PCAP",
            doc_id="PCAP.pdf",
            url="https://contractaciopublica.cat/portal-api/descarrega-document/111/AAA",
        )
    ]
    payload = {
        "publicacio": {
            "dadesPublicacio": {
                "dataTerminiPresentacioOSolicitud": "2026-12-09T22:59:00.000Z",
                "pressupostLicitacio": 28181.76,
                "plecsDeClausulesAdministratives": {
                    "ca": [
                        {"id": 111, "hash": "AAA", "nomDocument": "PCAP.pdf"},
                        {"id": 222, "hash": "BBB", "nomDocument": "Esmena_PCAP.pdf"},
                    ]
                },
                "plecsDePrescripcionsTecniques": [
                    {"id": 333, "hash": "CCC", "nomDocument": "PPT.pdf"}
                ],
                "altresDocuments": [
                    {"id": 222, "hash": "BBB", "nomDocument": "Duplicado.pdf"}
                ],
            }
        }
    }

    merged, metadata = parse_catalunya_licitacio_json(payload, existing)
    assert len(merged) == 3
    urls = [d.url for d in merged]
    assert "https://contractaciopublica.cat/portal-api/descarrega-document/222/BBB" in urls
    assert "https://contractaciopublica.cat/portal-api/descarrega-document/333/CCC" in urls
    assert metadata["pressupostLicitacio"] == 28181.76


def test_extract_pdf_scanned_detection(tmp_path: Path) -> None:
    # PDF con 1 página sin texto (p.ej. escaneado, total_chars < 200)
    scanned_pdf = tmp_path / "scanned.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(scanned_pdf)
    doc.close()

    extracted = extract_pdf_document(
        path=scanned_pdf,
        doc_type="PCAP",
        filename="scanned.pdf",
        source_url="https://example.org/scanned.pdf",
        sha256="abc",
        size_bytes=123,
    )
    assert extracted.is_scanned is True
    assert extracted.total_chars == 0

    # PDF con texto suficiente no debe marcarse como escaneado
    text_pdf = tmp_path / "text.pdf"
    doc2 = fitz.open()
    page = doc2.new_page()
    page.insert_textbox(
        fitz.Rect(72, 72, 500, 700),
        "Pliego de cláusulas administrativas particulares y prescripciones técnicas. " * 10,
    )
    doc2.save(text_pdf)
    doc2.close()

    extracted_ok = extract_pdf_document(
        path=text_pdf,
        doc_type="PCAP",
        filename="text.pdf",
        source_url="https://example.org/text.pdf",
        sha256="def",
        size_bytes=456,
    )
    assert extracted_ok.is_scanned is False
    assert extracted_ok.total_chars > 200


def test_galicia_anticaptcha_and_human_gate(tmp_path: Path) -> None:
    gal_cand = AuditCandidate(
        candidate_id="gal-1",
        atom_id="gal-1",
        expediente="GAL-2026-01",
        title="Servicio TI",
        organo_contratacion="Xunta de Galicia",
        region="Galicia",
        source="placsp_1044",
        link="https://www.contratosdegalicia.gal/licitacion?N=123",
    )
    assert is_galicia_captcha_blocked(gal_cand) is True

    other_cand = gal_cand.model_copy(
        update={"region": "Cataluña", "link": "https://contractaciopublica.cat/123"}
    )
    assert is_galicia_captcha_blocked(other_cand) is False

    cfg = RunConfig(base_dir=tmp_path)
    with pytest.raises(PermissionError):
        resolve_approved_candidates(cfg, approved=False)


def test_phase4_validators_pass_and_fail() -> None:
    ok_item = _sample_analysis()
    v_ok = validate_tender_analysis(ok_item, max_budget=70000.0)
    assert v_ok.passed is True
    assert v_ok.baremo_sum == 100.0

    # Fallo por suma de baremo != 100
    bad_baremo = _sample_analysis(baremo_puntos=90.0)
    v_b = validate_tender_analysis(bad_baremo, max_budget=70000.0)
    assert v_b.passed is False
    assert v_b.baremo_ok is False

    # Fallo por coherencia IVA
    bad_vat = _sample_analysis(pbl_sin_iva=30000.0, pbl_con_iva=35000.0)
    v_v = validate_tender_analysis(bad_vat, max_budget=70000.0)
    assert v_v.passed is False
    assert v_v.vat_ok is False

    # Fallo por superar presupuesto < 70.000 € sin IVA
    over_budget = _sample_analysis(pbl_sin_iva=70000.0, pbl_con_iva=84700.0, aviso_70k=True)
    v_o = validate_tender_analysis(over_budget, max_budget=70000.0)
    assert v_o.passed is False
    assert v_o.budget_ok is False

    # Aviso >70k con IVA correcto
    aviso_ok = _sample_analysis(pbl_sin_iva=57953.8, pbl_con_iva=70124.1, aviso_70k=True)
    v_a = validate_tender_analysis(aviso_ok, max_budget=70000.0)
    assert v_a.passed is True
    assert v_a.aviso_70k_con_iva_ok is True
    assert len(v_a.warnings) == 1

    # Fallo por falta de citas
    no_cites = _sample_analysis(citas_ok=False)
    v_c = validate_tender_analysis(no_cites, max_budget=70000.0)
    assert v_c.passed is False
    assert v_c.citations_ok is False


def test_phase4_outputs_markdown_json_csv(tmp_path: Path) -> None:
    cfg = RunConfig(base_dir=tmp_path)
    cfg.processed_dir.mkdir(parents=True, exist_ok=True)
    (cfg.processed_dir / "phase3_approved.json").write_text("[]", encoding="utf-8")

    included = _sample_analysis(
        candidate_id="inc-1",
        expediente="EXP-INC",
        pbl_sin_iva=57953.8,
        pbl_con_iva=70124.1,
        vec=None,
        aviso_70k=True,
    )
    excluded = _sample_analysis(
        candidate_id="exc-1",
        expediente="EXP-EXC",
        pbl_sin_iva=14235.8,
        pbl_con_iva=17225.32,
        incluida=False,
        motivo_exclusion="BPO manual sin software",
    )
    (cfg.processed_dir / "phase4_extractions.json").write_text(
        json.dumps([included.model_dump(mode="json"), excluded.model_dump(mode="json")]),
        encoding="utf-8",
    )

    summary = run_phase4(cfg)
    assert summary["included_count"] == 1
    assert summary["excluded_post_ppt_count"] == 1

    md_text = Path(summary["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "Nota Metodológica" in md_text
    assert "Exclusiones Documentadas Post-PPT" in md_text
    assert "BPO manual sin software" in md_text
    assert "⚠️ >70k con IVA" in md_text
    assert "No consta en pliegos" in md_text

    csv_bytes = Path(summary["outputs"]["csv"]).read_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    with Path(summary["outputs"]["csv"]).open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["expediente"] == "EXP-INC"
    assert rows[0]["aviso_supera_70k_con_iva"] == "SI"
