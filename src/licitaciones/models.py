"""Esquemas Pydantic para licitaciones, lotes, documentos y auditoría."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class DocumentRef(BaseModel):
    """Referencia a un documento oficial (PCAP, PPT o anexo)."""

    doc_type: Literal["PCAP", "PPT", "ANEXO", "OTRO"] = "OTRO"
    doc_id: str | None = None
    title: str | None = None
    url: str


class NoticeRef(BaseModel):
    """Anuncio publicado en ValidNoticeInfo o equivalente."""

    notice_type_code: str
    publication_media_name: str | None = None
    issue_date: str | None = None  # YYYY-MM-DD


class LotRecord(BaseModel):
    """Lote individual dentro de una licitación."""

    lot_id: str
    title: str
    pbl_sin_iva: float | None = None
    pbl_con_iva: float | None = None
    vec: float | None = None
    cpv_codes: list[str] = Field(default_factory=list)


class TenderRecord(BaseModel):
    """Registro normalizado de un expediente de licitación."""

    atom_id: str
    expediente: str
    title: str
    organo_contratacion: str
    source: str  # placsp_643, placsp_1044, catalunya_socrata, madrid_atom, navarra_ckan
    region: str
    status_code: str | None = None
    is_cancelled_or_withdrawn: bool = False
    procedure_code: str | None = None
    contract_type_code: str | None = None
    contract_subtype_code: str | None = None
    first_cn_date: str | None = None
    first_perfil_cn_date: str | None = None
    atom_updated: str | None = None
    pbl_sin_iva: float | None = None
    pbl_con_iva: float | None = None
    vec: float | None = None
    cpv_codes: list[str] = Field(default_factory=list)
    deadline_date: str | None = None
    deadline_time: str | None = None
    link: str | None = None
    url_json_licitacio: str | None = None
    lots: list[LotRecord] = Field(default_factory=list)
    notices: list[NoticeRef] = Field(default_factory=list)
    documents: list[DocumentRef] = Field(default_factory=list)
    reconciliation_notes: list[str] = Field(default_factory=list)


class AuditCandidate(BaseModel):
    """Elemento evaluado en Fase 2 (a nivel de expediente o lote)."""

    candidate_id: str
    atom_id: str
    expediente: str
    title: str
    organo_contratacion: str
    region: str
    source: str
    status_code: str | None = None
    lot_id: str | None = None
    lot_title: str | None = None
    pbl_sin_iva: float | None = None
    pbl_con_iva: float | None = None
    vec: float | None = None
    parent_pbl_sin_iva: float | None = None
    cpv_codes: list[str] = Field(default_factory=list)
    link: str | None = None
    url_json_licitacio: str | None = None
    documents: list[DocumentRef] = Field(default_factory=list)
    is_cancelled_or_withdrawn: bool = False
    flags: list[str] = Field(default_factory=list)
    tech_prefilter_match: bool = False
    tech_match_reasons: list[str] = Field(default_factory=list)
    budget_band: Literal["within_budget", "borderline_budget", "over_budget", "no_budget"] = (
        "no_budget"
    )
    decision: Literal["selected", "discarded"] = "discarded"
    discard_reason: str | None = None
    first_cn_date: str | None = None
    deadline_date: str | None = None
    deadline_time: str | None = None


class ExtractedPage(BaseModel):
    """Página individual extraída de un pliego o anexo."""

    page_number: int
    char_count: int
    image_count: int
    likely_scanned: bool
    text: str
    tables: list[list[list[str | None]]] = Field(default_factory=list)


class ExtractedDocument(BaseModel):
    """Documento oficial descargado y extraído en Fase 3."""

    doc_type: str
    filename: str
    source_url: str
    local_path: str
    file_format: str
    sha256: str
    size_bytes: int
    page_count: int = 0
    total_chars: int = 0
    scanned_pages: list[int] = Field(default_factory=list)
    is_scanned: bool = False
    extraction_warning: str | None = None
    pages: list[ExtractedPage] = Field(default_factory=list)


class TenderPliegosBundle(BaseModel):
    """Conjunto de pliegos y metadatos descargados para un expediente."""

    expediente: str
    region: str
    source: str
    status_code: str | None = None
    captcha_blocked: bool = False
    missing_docs: list[str] = Field(default_factory=list)
    documents: list[ExtractedDocument] = Field(default_factory=list)
    metadata_from_json: dict[str, Any] = Field(default_factory=dict)


class BaremoCriterion(BaseModel):
    """Criterio individual de valoración en el baremo."""

    criterio: str
    puntos: float
    tipo: Literal["automatico", "juicio_valor", "otro"] = "automatico"
    como_se_calcula: str
    cita: str


class QuePidenBlock(BaseModel):
    """Bloque 1: objeto y trabajos concretos."""

    resumen_objeto: str
    trabajos_concretos: list[str] = Field(default_factory=list)
    citas: list[str] = Field(default_factory=list)


class CuantoPaganBlock(BaseModel):
    """Bloque 2: presupuesto, VEC, duración, prórrogas y forma de pago."""

    pbl_sin_iva: float
    tipo_iva_pct: float = 21.0
    pbl_con_iva: float
    vec: float | None = None
    duracion: str
    prorrogas: str
    forma_pago: str
    citas: list[str] = Field(default_factory=list)


class BaremoBlock(BaseModel):
    """Bloque 3: criterios de adjudicación, fórmula de precio y anormalidad."""

    puntuacion_maxima_declarada: float = 100.0
    criterios: list[BaremoCriterion] = Field(default_factory=list)
    formula_precio_literal: str
    criterio_anormalidad_baja_temeraria: str
    citas: list[str] = Field(default_factory=list)


class CierreBlock(BaseModel):
    """Bloque 4: fecha/hora límite y medio de presentación."""

    fecha_hora_cierre: str
    medio_presentacion: str
    citas: list[str] = Field(default_factory=list)


class ValidationSummary(BaseModel):
    """Resultado de la validación matemática y documental de Fase 4."""

    passed: bool
    baremo_sum: float
    baremo_ok: bool
    vat_ok: bool
    budget_ok: bool
    aviso_70k_con_iva_ok: bool
    citations_ok: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FinalTenderAnalysis(BaseModel):
    """Ficha completa de análisis en Fase 4 para una licitación o lote."""

    candidate_id: str
    expediente: str
    organo_contratacion: str
    titulo_castellano: str
    titulo_original: str
    lote_id: str | None = None
    lote_titulo: str | None = None
    enlace_directo: str
    estado: str
    ccaa_plataforma: str
    aviso_supera_70k_con_iva: bool = False
    incluida_en_informe_final: bool = True
    motivo_exclusion_post_ppt: str | None = None
    decision_ppt_nota: str | None = None
    que_piden: QuePidenBlock
    cuanto_pagan: CuantoPaganBlock
    baremo: BaremoBlock
    cierre: CierreBlock
    validation: ValidationSummary | None = None
