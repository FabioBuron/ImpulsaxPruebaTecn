"""Fase 3: Descarga secuencial y extracción documental de pliegos (tras Gate Humano)."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import docx
import fitz  # pymupdf
import pdfplumber

from licitaciones.config import RunConfig
from licitaciones.http_client import SequentialHttpClient
from licitaciones.models import (
    AuditCandidate,
    DocumentRef,
    ExtractedDocument,
    ExtractedPage,
    TenderPliegosBundle,
)

CAT_DOC_TYPE_MAP: list[tuple[str, str]] = [
    ("plecsDeClausulesAdministratives", "PCAP"),
    ("plecsDePrescripcionsTecniques", "PPT"),
    ("altresDocuments", "ANEXO"),
    ("memoriaJustificativaContracte", "ANEXO"),
]

CAT_METADATA_KEYS: tuple[str, ...] = (
    "dataTerminiPresentacioOSolicitud",
    "adrecaElectronicaPresentacioOfertes",
    "duradaTermini",
    "criterisAdjudicacio",
    "pressupostLicitacioAmbIva",
    "pressupostLicitacioSenseIva",
    "valorEstimatContracte",
    "llocPresentacioOfertes",
    "observacions",
)


def sanitize_expediente(expediente: str) -> str:
    """Convierte un número de expediente en un nombre de directorio seguro."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", expediente).strip("_") or "sin_expediente"


def resolve_approved_candidates(
    cfg: RunConfig,
    *,
    approved: bool = False,
    include_ids: list[str] | None = None,
    exclude_ids: list[str] | None = None,
) -> list[AuditCandidate]:
    """Aplica el Gate Humano y persiste `phase3_approved.json`.

    Si `approved=False` y no existe `phase3_approved.json`, lanza `PermissionError`.
    """
    approved_path = cfg.processed_dir / "phase3_approved.json"
    include_set = {x.strip() for x in (include_ids or []) if x.strip()}
    exclude_set = {x.strip() for x in (exclude_ids or []) if x.strip()}

    if not approved:
        if approved_path.exists() and not include_set and not exclude_set:
            raw = json.loads(approved_path.read_text(encoding="utf-8"))
            return [AuditCandidate.model_validate(item) for item in raw]
        raise PermissionError(
            "Gate Humano obligatorio: debes aprobar explícitamente los candidatos con "
            "`--approved` (opcionalmente con `--include`/`--exclude`) antes de ejecutar Fase 3."
        )

    selected_path = cfg.processed_dir / "phase2_selected.json"
    discarded_path = cfg.processed_dir / "phase2_discarded_audit.json"
    if not selected_path.exists():
        raise FileNotFoundError(f"No existe {selected_path}. Ejecuta Fase 2 primero.")

    selected_raw = json.loads(selected_path.read_text(encoding="utf-8"))
    candidates = [AuditCandidate.model_validate(item) for item in selected_raw]

    if exclude_set:
        candidates = [
            c
            for c in candidates
            if c.expediente not in exclude_set and c.candidate_id not in exclude_set
        ]

    if include_set:
        existing_keys = {c.candidate_id for c in candidates} | {c.expediente for c in candidates}
        pool: list[AuditCandidate] = []
        if discarded_path.exists():
            discarded_raw = json.loads(discarded_path.read_text(encoding="utf-8"))
            pool = [AuditCandidate.model_validate(item) for item in discarded_raw]

        for item in pool:
            if (
                item.expediente in include_set or item.candidate_id in include_set
            ) and item.candidate_id not in existing_keys:
                item_copy = item.model_copy(update={"decision": "selected", "discard_reason": None})
                candidates.append(item_copy)
                existing_keys.add(item.candidate_id)

    cfg.processed_dir.mkdir(parents=True, exist_ok=True)
    approved_path.write_text(
        json.dumps([c.model_dump(mode="json") for c in candidates], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return candidates


def _cat_descarrega_key(url: str) -> str | None:
    """Extrae el identificador numérico de una URL descarrega-document de Cataluña."""
    m = re.search(r"/descarrega-document/(\d+)/", url)
    return m.group(1) if m else None


def _flatten_cat_doc_entries(raw_items: Any) -> list[dict[str, Any]]:
    """Aplana entradas documentales de PSCP (lista directa o dict por idioma ca/es/en/oc)."""
    if not raw_items:
        return []
    if isinstance(raw_items, list):
        return [x for x in raw_items if isinstance(x, dict)]
    if isinstance(raw_items, dict):
        if "id" in raw_items or "hash" in raw_items or "idDocument" in raw_items:
            return [raw_items]
        out: list[dict[str, Any]] = []
        for lang in ("ca", "es", "en", "oc"):
            val = raw_items.get(lang)
            if isinstance(val, list):
                out.extend(x for x in val if isinstance(x, dict))
        for k, val in raw_items.items():
            if k not in ("ca", "es", "en", "oc") and isinstance(val, list):
                out.extend(x for x in val if isinstance(x, dict))
        return out
    return []


def parse_catalunya_licitacio_json(
    payload: dict[str, Any], existing_docs: list[DocumentRef]
) -> tuple[list[DocumentRef], dict[str, Any]]:
    """Extrae documentos deduplicados y metadatos clave del JSON `licitacio.json` de PSCP."""
    dades = (
        payload.get("publicacio", {}).get("dadesPublicacio")
        if isinstance(payload.get("publicacio"), dict)
        else None
    )
    if not isinstance(dades, dict):
        dades = payload.get("dadesPublicacio") if isinstance(payload.get("dadesPublicacio"), dict) else payload

    metadata: dict[str, Any] = {}
    for key in (
        *CAT_METADATA_KEYS,
        "pressupostLicitacio",
        "pressupostBaseLicitacioAmbIva",
        "iva",
        "preveuenProrroguesAlsPlecs",
        "informacioComplementariaProrroga",
    ):
        if key in dades and dades[key] is not None:
            metadata[key] = dades[key]

    merged: list[DocumentRef] = list(existing_docs)
    seen_urls: set[str] = {d.url for d in merged}
    seen_cat_ids: set[str] = {
        key for d in merged if (key := _cat_descarrega_key(d.url)) is not None
    }

    for field_name, doc_type in CAT_DOC_TYPE_MAP:
        items = _flatten_cat_doc_entries(dades.get(field_name))
        for entry in items:
            doc_id_val = entry.get("id") or entry.get("idDocument") or entry.get("codi")
            doc_hash = entry.get("hash") or entry.get("hashDocument")
            if not doc_id_val or not doc_hash:
                continue
            doc_id_str = str(doc_id_val)
            url = f"https://contractaciopublica.cat/portal-api/descarrega-document/{doc_id_str}/{doc_hash}"
            if url in seen_urls or doc_id_str in seen_cat_ids:
                continue
            filename = (
                entry.get("nomDocument")
                or entry.get("titol")
                or entry.get("nom")
                or entry.get("descripcio")
                or f"{doc_type}_{doc_id_str}.pdf"
            )
            merged.append(
                DocumentRef(
                    doc_type=doc_type,  # type: ignore[arg-type]
                    doc_id=str(filename),
                    title=entry.get("descripcio") or entry.get("titol"),
                    url=url,
                )
            )
            seen_urls.add(url)
            seen_cat_ids.add(doc_id_str)

    return merged, metadata


def is_galicia_captcha_blocked(candidate: AuditCandidate) -> bool:
    """Detecta si una licitación pertenece a Galicia (contratosdegalicia.gal con reCAPTCHA)."""
    if candidate.region.lower() == "galicia":
        return True
    if candidate.link and "contratosdegalicia.gal" in candidate.link.lower():
        return True
    return any("contratosdegalicia.gal" in d.url.lower() for d in candidate.documents)


def detect_file_format(filename: str, content: bytes) -> str:
    """Detecta el formato real del archivo a partir de magic bytes y extensión."""
    if content.startswith(b"%PDF"):
        return "pdf"
    if content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "doc"
    if content.startswith(b"PK\x03\x04"):
        ext = Path(filename).suffix.lower()
        if ext == ".docx":
            return "docx"
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    return "docx"
        except zipfile.BadZipFile:
            pass
        return "zip"
    ext = Path(filename).suffix.lower().lstrip(".")
    return ext or "bin"


def extract_pdf_document(
    *,
    path: Path,
    doc_type: str,
    filename: str,
    source_url: str,
    sha256: str,
    size_bytes: int,
) -> ExtractedDocument:
    """Extrae texto, conteo de imágenes y tablas de un PDF usando PyMuPDF + pdfplumber."""
    pages: list[ExtractedPage] = []
    warnings: list[str] = []

    pdf_doc = fitz.open(path)
    try:
        plumber_tables_by_page: list[list[list[list[str | None]]]] = []
        try:
            with pdfplumber.open(path) as plumber_pdf:
                for p in plumber_pdf.pages:
                    raw_tables = p.extract_tables() or []
                    cleaned_tables: list[list[list[str | None]]] = [
                        [[cell if cell is not None else None for cell in row] for row in tbl]
                        for tbl in raw_tables
                    ]
                    plumber_tables_by_page.append(cleaned_tables)
        except Exception as exc:
            warnings.append(f"pdfplumber warning: {exc}")
            plumber_tables_by_page = [[] for _ in range(len(pdf_doc))]

        for idx, page in enumerate(pdf_doc):
            text = page.get_text("text") or ""
            image_count = len(page.get_images(full=True))
            char_count = len(text.strip())
            likely_scanned = char_count < 40 and image_count > 0
            tables = plumber_tables_by_page[idx] if idx < len(plumber_tables_by_page) else []
            pages.append(
                ExtractedPage(
                    page_number=idx + 1,
                    char_count=char_count,
                    image_count=image_count,
                    likely_scanned=likely_scanned,
                    text=text,
                    tables=tables,
                )
            )
    finally:
        pdf_doc.close()

    page_count = len(pages)
    total_chars = sum(p.char_count for p in pages)
    scanned_pages = [p.page_number for p in pages if p.likely_scanned]
    is_scanned = (len(scanned_pages) / max(page_count, 1) > 0.30) or (
        page_count > 0 and total_chars < 200
    )

    return ExtractedDocument(
        doc_type=doc_type,
        filename=filename,
        source_url=source_url,
        local_path=str(path),
        file_format="pdf",
        sha256=sha256,
        size_bytes=size_bytes,
        page_count=page_count,
        total_chars=total_chars,
        scanned_pages=scanned_pages,
        is_scanned=is_scanned,
        extraction_warning="; ".join(warnings) if warnings else None,
        pages=pages,
    )


def extract_docx_document(
    *,
    path: Path,
    doc_type: str,
    filename: str,
    source_url: str,
    sha256: str,
    size_bytes: int,
) -> ExtractedDocument:
    """Extrae párrafos y tablas de un archivo DOCX con python-docx."""
    document = docx.Document(str(path))
    paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    tables: list[list[list[str | None]]] = [
        [[cell.text.strip() for cell in row.cells] for row in table.rows]
        for table in document.tables
    ]
    full_text = "\n".join(paragraphs)
    char_count = len(full_text)
    page = ExtractedPage(
        page_number=1,
        char_count=char_count,
        image_count=0,
        likely_scanned=False,
        text=full_text,
        tables=tables,
    )
    return ExtractedDocument(
        doc_type=doc_type,
        filename=filename,
        source_url=source_url,
        local_path=str(path),
        file_format="docx",
        sha256=sha256,
        size_bytes=size_bytes,
        page_count=1,
        total_chars=char_count,
        scanned_pages=[],
        is_scanned=False,
        extraction_warning=None,
        pages=[page],
    )


def _extract_single_file(
    *,
    path: Path,
    content: bytes,
    doc_type: str,
    filename: str,
    source_url: str,
) -> list[ExtractedDocument]:
    """Despacha la extracción según el formato real del archivo (PDF, DOCX, DOC, ZIP)."""
    sha256 = hashlib.sha256(content).hexdigest()
    size_bytes = len(content)
    fmt = detect_file_format(filename, content)

    if fmt == "pdf":
        return [
            extract_pdf_document(
                path=path,
                doc_type=doc_type,
                filename=filename,
                source_url=source_url,
                sha256=sha256,
                size_bytes=size_bytes,
            )
        ]

    if fmt == "docx":
        return [
            extract_docx_document(
                path=path,
                doc_type=doc_type,
                filename=filename,
                source_url=source_url,
                sha256=sha256,
                size_bytes=size_bytes,
            )
        ]

    if fmt == "doc":
        return [
            ExtractedDocument(
                doc_type=doc_type,
                filename=filename,
                source_url=source_url,
                local_path=str(path),
                file_format="doc",
                sha256=sha256,
                size_bytes=size_bytes,
                page_count=0,
                total_chars=0,
                scanned_pages=[],
                is_scanned=False,
                extraction_warning="Formato binario legado .doc (OLE); omitida extracción de texto.",
                pages=[],
            )
        ]

    if fmt == "zip":
        extracted: list[ExtractedDocument] = []
        unpack_dir = path.parent / f"{path.stem}_unzipped"
        unpack_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                safe_member_name = Path(member.filename).name
                if not safe_member_name:
                    continue
                member_bytes = zf.read(member)
                member_path = unpack_dir / safe_member_name
                member_path.write_bytes(member_bytes)
                extracted.extend(
                    _extract_single_file(
                        path=member_path,
                        content=member_bytes,
                        doc_type=doc_type,
                        filename=safe_member_name,
                        source_url=source_url,
                    )
                )
        return extracted

    return [
        ExtractedDocument(
            doc_type=doc_type,
            filename=filename,
            source_url=source_url,
            local_path=str(path),
            file_format=fmt,
            sha256=sha256,
            size_bytes=size_bytes,
            page_count=0,
            total_chars=0,
            scanned_pages=[],
            is_scanned=False,
            extraction_warning=f"Formato no soportado para extracción de texto: {fmt}",
            pages=[],
        )
    ]


def _choose_filename(doc: DocumentRef, idx: int) -> str:
    candidate = doc.doc_id or doc.title or Path(urlparse(doc.url).path).name or f"{doc.doc_type}_{idx}"
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", candidate).strip("_")
    if not safe:
        safe = f"{doc.doc_type}_{idx}"
    if "." not in safe:
        safe = f"{safe}.pdf"
    return safe


def run_phase3(
    cfg: RunConfig,
    *,
    approved: bool = False,
    include_ids: list[str] | None = None,
    exclude_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Ejecuta la Fase 3: descarga secuencial de pliegos y extracción documental."""
    candidates = resolve_approved_candidates(
        cfg, approved=approved, include_ids=include_ids, exclude_ids=exclude_ids
    )

    # Agrupar por expediente para no descargar ni extraer dos veces los mismos pliegos
    by_exp: dict[str, list[AuditCandidate]] = {}
    for c in candidates:
        by_exp.setdefault(c.expediente, []).append(c)

    extracted_dir = cfg.processed_dir / "pliegos_extracted"
    extracted_dir.mkdir(parents=True, exist_ok=True)

    manifest_entries: list[dict[str, Any]] = []

    with SequentialHttpClient(cfg.raw_dir) as http:
        for exp, group in by_exp.items():
            primary = group[0]
            sanitized = sanitize_expediente(exp)
            raw_source = f"pliegos/{cfg.target_date_str}/{sanitized}"

            if is_galicia_captcha_blocked(primary):
                bundle = TenderPliegosBundle(
                    expediente=exp,
                    region=primary.region,
                    source=primary.source,
                    status_code=primary.status_code,
                    captcha_blocked=True,
                    missing_docs=["PCAP", "PPT"],
                    documents=[],
                    metadata_from_json={},
                )
                out_path = extracted_dir / f"{sanitized}.json"
                out_path.write_text(bundle.model_dump_json(indent=2), encoding="utf-8")
                manifest_entries.append(
                    {
                        "expediente": exp,
                        "sanitized": sanitized,
                        "region": primary.region,
                        "captcha_blocked": True,
                        "missing_docs": bundle.missing_docs,
                        "documents": [],
                        "bundle_path": str(out_path),
                    }
                )
                continue

            docs_to_fetch: list[DocumentRef] = list(primary.documents)
            metadata_from_json: dict[str, Any] = {}

            if primary.url_json_licitacio:
                json_bytes, _ = http.get_bytes(
                    primary.url_json_licitacio,
                    source=raw_source,
                    validate_as="json",
                    immutable=True,
                    filename_hint="licitacio.json",
                )
                cat_payload = json.loads(json_bytes.decode("utf-8"))
                docs_to_fetch, metadata_from_json = parse_catalunya_licitacio_json(
                    cat_payload, docs_to_fetch
                )

            extracted_docs: list[ExtractedDocument] = []
            seen_filenames: set[str] = set()
            failed_types: set[str] = set()

            for idx, doc_ref in enumerate(docs_to_fetch, start=1):
                filename = _choose_filename(doc_ref, idx)
                if filename in seen_filenames:
                    stem = Path(filename).stem
                    suffix = Path(filename).suffix
                    filename = f"{stem}_{idx}{suffix}"
                seen_filenames.add(filename)

                try:
                    content, _ = http.get_bytes(
                        doc_ref.url,
                        source=raw_source,
                        validate_as="none",
                        immutable=True,
                        filename_hint=filename,
                    )
                    local_path = cfg.raw_dir / raw_source / filename
                    docs_from_file = _extract_single_file(
                        path=local_path,
                        content=content,
                        doc_type=doc_ref.doc_type,
                        filename=filename,
                        source_url=doc_ref.url,
                    )
                    extracted_docs.extend(docs_from_file)
                except Exception as exc:
                    failed_types.add(doc_ref.doc_type)
                    extracted_docs.append(
                        ExtractedDocument(
                            doc_type=doc_ref.doc_type,
                            filename=filename,
                            source_url=doc_ref.url,
                            local_path=str(cfg.raw_dir / raw_source / filename),
                            file_format="error",
                            sha256="",
                            size_bytes=0,
                            extraction_warning=f"Error descargando/extrayendo: {exc}",
                        )
                    )

            present_ok_types = {
                d.doc_type for d in extracted_docs if d.file_format != "error"
            }
            missing_docs = [
                req for req in ("PCAP", "PPT") if req not in present_ok_types or req in failed_types
            ]

            bundle = TenderPliegosBundle(
                expediente=exp,
                region=primary.region,
                source=primary.source,
                status_code=primary.status_code,
                captcha_blocked=False,
                missing_docs=missing_docs,
                documents=extracted_docs,
                metadata_from_json=metadata_from_json,
            )
            out_path = extracted_dir / f"{sanitized}.json"
            out_path.write_text(bundle.model_dump_json(indent=2), encoding="utf-8")

            manifest_entries.append(
                {
                    "expediente": exp,
                    "sanitized": sanitized,
                    "region": primary.region,
                    "captcha_blocked": False,
                    "missing_docs": missing_docs,
                    "bundle_path": str(out_path),
                    "documents": [
                        {
                            "doc_type": d.doc_type,
                            "filename": d.filename,
                            "file_format": d.file_format,
                            "page_count": d.page_count,
                            "total_chars": d.total_chars,
                            "scanned_pages": d.scanned_pages,
                            "is_scanned": d.is_scanned,
                            "extraction_warning": d.extraction_warning,
                        }
                        for d in extracted_docs
                    ],
                }
            )

    manifest = {
        "date": cfg.target_date_str,
        "approved_candidates": len(candidates),
        "expedientes_count": len(by_exp),
        "has_missing_docs": any(bool(e["missing_docs"]) for e in manifest_entries),
        "has_scanned_docs": any(
            d["is_scanned"] for e in manifest_entries for d in e["documents"]
        ),
        "has_captcha_blocked": any(e["captcha_blocked"] for e in manifest_entries),
        "expedientes": manifest_entries,
    }
    manifest_path = cfg.processed_dir / "phase3_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
