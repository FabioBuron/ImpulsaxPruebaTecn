"""Parser XML CODICE Atom para PLACSP (643/1044) y Madrid Atom."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from lxml import etree

from licitaciones.http_client import SequentialHttpClient
from licitaciones.models import DocumentRef, LotRecord, NoticeRef, TenderRecord

ATOM_NS = "http://www.w3.org/2005/Atom"
CANCELLED_STATUSES = {"ANUL", "DES", "REN"}


@dataclass
class AtomIngestStats:
    """Estadísticas de recorrido de un feed Atom."""

    source: str
    root_url: str
    pages_fetched: int = 0
    pages_from_cache: int = 0
    raw_entries_seen: int = 0
    unique_tenders: int = 0
    min_updated_seen: str | None = None
    max_updated_seen: str | None = None
    reached_cutoff: bool = False
    stopped_reason: str = ""


def _localname(el: etree._Element) -> str:
    return etree.QName(el.tag).localname


def _child_by_name(parent: etree._Element, name: str) -> etree._Element | None:
    for child in parent:
        if isinstance(child.tag, str) and _localname(child) == name:
            return child
    return None


def _children_by_name(parent: etree._Element, name: str) -> list[etree._Element]:
    return [c for c in parent if isinstance(c.tag, str) and _localname(c) == name]


def _child_text(parent: etree._Element | None, name: str) -> str | None:
    if parent is None:
        return None
    child = _child_by_name(parent, name)
    if child is not None and child.text:
        text = child.text.strip()
        return text or None
    return None


def _to_float(val: str | None) -> float | None:
    if val is None:
        return None
    try:
        return float(val.strip().replace(",", "."))
    except ValueError:
        return None


def _parse_iso_datetime(val: str, tz: ZoneInfo) -> datetime:
    cleaned = val.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _normalize_date_str(val: str | None) -> str | None:
    if not val:
        return None
    text = val.strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return text


def _map_region(source: str, link: str | None, website: str | None, atom_id: str) -> str:
    if source == "madrid_atom":
        return "Comunidad de Madrid"
    candidates = " ".join(x for x in (link, website, atom_id) if x).lower()
    if any(d in candidates for d in ("contractaciopublica.cat", "gencat.cat", "transparenciacatalunya.cat")):
        return "Cataluña"
    if any(d in candidates for d in ("euskadi.eus", "kontratazioa")):
        return "País Vasco"
    if any(d in candidates for d in ("juntadeandalucia.es", "junta-andalucia.es")):
        return "Andalucía"
    if any(d in candidates for d in ("comunidad.madrid", "madrid.org")):
        return "Comunidad de Madrid"
    if any(d in candidates for d in ("contratosdegalicia.gal", "xunta.gal")):
        return "Galicia"
    if any(d in candidates for d in ("navarra.es",)):
        return "Navarra"
    return "PLACSP (Estatal/Adheridas)"


def _parse_budget_amount(project_el: etree._Element | None) -> tuple[float | None, float | None, float | None]:
    if project_el is None:
        return None, None, None
    budget_el = _child_by_name(project_el, "BudgetAmount")
    if budget_el is None:
        return None, None, None
    pbl_sin_iva = _to_float(_child_text(budget_el, "TaxExclusiveAmount"))
    pbl_con_iva = _to_float(_child_text(budget_el, "TotalAmount"))
    vec = _to_float(_child_text(budget_el, "EstimatedOverallContractAmount"))
    return pbl_sin_iva, pbl_con_iva, vec


def _parse_cpv_codes(project_el: etree._Element | None) -> list[str]:
    if project_el is None:
        return []
    codes: list[str] = []
    for comm_el in _children_by_name(project_el, "RequiredCommodityClassification"):
        code = _child_text(comm_el, "ItemClassificationCode")
        if code and code not in codes:
            codes.append(code)
    return codes


def _parse_documents(cfs_el: etree._Element) -> list[DocumentRef]:
    docs: list[DocumentRef] = []
    seen_urls: set[tuple[str, str]] = set()
    tag_map = {
        "LegalDocumentReference": "PCAP",
        "TechnicalDocumentReference": "PPT",
        "AdditionalDocumentReference": "ANEXO",
    }

    containers = [cfs_el]
    tendering_terms = _child_by_name(cfs_el, "TenderingTerms")
    if tendering_terms is not None:
        containers.append(tendering_terms)

    for container in containers:
        for child in container:
            if not isinstance(child.tag, str):
                continue
            lname = _localname(child)
            if lname not in tag_map:
                continue
            doc_type = tag_map[lname]
            doc_id = _child_text(child, "ID")
            title = _child_text(child, "DocumentType") or _child_text(child, "Name")
            attachment = _child_by_name(child, "Attachment")
            ext_ref = _child_by_name(attachment, "ExternalReference") if attachment is not None else None
            url = _child_text(ext_ref, "URI")
            if url and (doc_type, url) not in seen_urls:
                seen_urls.add((doc_type, url))
                docs.append(
                    DocumentRef(
                        doc_type=doc_type,  # type: ignore[arg-type]
                        doc_id=doc_id,
                        title=title,
                        url=url,
                    )
                )
    return docs


def _parse_notices(cfs_el: etree._Element) -> list[NoticeRef]:
    notices: list[NoticeRef] = []
    for notice_el in _children_by_name(cfs_el, "ValidNoticeInfo"):
        notice_type = _child_text(notice_el, "NoticeTypeCode") or ""
        pub_statuses = _children_by_name(notice_el, "AdditionalPublicationStatus")
        if not pub_statuses:
            if notice_type:
                notices.append(NoticeRef(notice_type_code=notice_type))
            continue
        for pub_status in pub_statuses:
            media_name = _child_text(pub_status, "PublicationMediaName")
            doc_refs = _children_by_name(pub_status, "AdditionalPublicationDocumentReference")
            if not doc_refs:
                notices.append(
                    NoticeRef(
                        notice_type_code=notice_type,
                        publication_media_name=media_name,
                    )
                )
                continue
            for doc_ref in doc_refs:
                issue_date = _normalize_date_str(_child_text(doc_ref, "IssueDate"))
                notices.append(
                    NoticeRef(
                        notice_type_code=notice_type,
                        publication_media_name=media_name,
                        issue_date=issue_date,
                    )
                )
    return notices


def compute_cn_dates(notices: Iterable[NoticeRef]) -> tuple[str | None, str | None]:
    """Calcula (first_cn_date, first_perfil_cn_date) a partir de ValidNoticeInfo."""
    cn_dates: list[str] = []
    perfil_cn_dates: list[str] = []
    for n in notices:
        if n.notice_type_code == "DOC_CN" and n.issue_date:
            cn_dates.append(n.issue_date)
            media = (n.publication_media_name or "").lower()
            if "perfil" in media:
                perfil_cn_dates.append(n.issue_date)
    first_cn = min(cn_dates) if cn_dates else None
    first_perfil_cn = min(perfil_cn_dates) if perfil_cn_dates else None
    return first_cn, first_perfil_cn


def parse_atom_entry(
    entry_el: etree._Element,
    *,
    source: str,
    tz: ZoneInfo,
) -> tuple[TenderRecord | None, datetime | None]:
    """Parsea un <atom:entry> CODICE a TenderRecord sin contaminar el padre con lotes."""
    atom_id = _child_text(entry_el, "id")
    updated_raw = _child_text(entry_el, "updated")
    atom_title = _child_text(entry_el, "title") or ""
    if not atom_id or not updated_raw:
        return None, None

    updated_dt = _parse_iso_datetime(updated_raw, tz)
    link_href: str | None = None
    for link_el in _children_by_name(entry_el, "link"):
        rel = link_el.get("rel")
        href = link_el.get("href")
        if href and (rel is None or rel == "alternate"):
            link_href = href
            break

    cfs_el = _child_by_name(entry_el, "ContractFolderStatus")
    if cfs_el is None:
        return None, updated_dt

    expediente = _child_text(cfs_el, "ContractFolderID") or atom_id
    status_code = _child_text(cfs_el, "ContractFolderStatusCode")
    is_cancelled = (status_code or "").upper() in CANCELLED_STATUSES

    # Órgano de contratación y URL del perfil
    located_party = _child_by_name(cfs_el, "LocatedContractingParty")
    party_el = _child_by_name(located_party, "Party") if located_party is not None else None
    party_name_el = _child_by_name(party_el, "PartyName") if party_el is not None else None
    organo = _child_text(party_name_el, "Name") or "Órgano no especificado"
    website = _child_text(party_el, "WebsiteURI") or _child_text(located_party, "BuyerProfileURIID")

    # SOLO hijo directo cac:ProcurementProject de ContractFolderStatus (nunca lotes)
    parent_project = _child_by_name(cfs_el, "ProcurementProject")
    title = _child_text(parent_project, "Name") or atom_title or expediente
    contract_type = _child_text(parent_project, "TypeCode")
    contract_subtype = _child_text(parent_project, "SubTypeCode")
    pbl_sin_iva, pbl_con_iva, vec = _parse_budget_amount(parent_project)
    cpv_codes = _parse_cpv_codes(parent_project)

    # Lotes (hijos directos cac:ProcurementProjectLot)
    lots: list[LotRecord] = []
    for lot_el in _children_by_name(cfs_el, "ProcurementProjectLot"):
        lot_id = _child_text(lot_el, "ID") or str(len(lots) + 1)
        lot_project = _child_by_name(lot_el, "ProcurementProject")
        lot_title = _child_text(lot_project, "Name") or f"Lote {lot_id}"
        l_sin, l_con, l_vec = _parse_budget_amount(lot_project)
        l_cpv = _parse_cpv_codes(lot_project)
        lots.append(
            LotRecord(
                lot_id=lot_id,
                title=lot_title,
                pbl_sin_iva=l_sin,
                pbl_con_iva=l_con,
                vec=l_vec,
                cpv_codes=l_cpv,
            )
        )

    # Proceso de licitación y plazo
    tendering_process = _child_by_name(cfs_el, "TenderingProcess")
    procedure_code = _child_text(tendering_process, "ProcedureCode")
    deadline_period = (
        _child_by_name(tendering_process, "TenderSubmissionDeadlinePeriod")
        if tendering_process is not None
        else None
    )
    deadline_date = _normalize_date_str(_child_text(deadline_period, "EndDate"))
    deadline_time = _child_text(deadline_period, "EndTime")

    notices = _parse_notices(cfs_el)
    first_cn_date, first_perfil_cn_date = compute_cn_dates(notices)
    documents = _parse_documents(cfs_el)
    region = _map_region(source, link_href, website, atom_id)

    record = TenderRecord(
        atom_id=atom_id,
        expediente=expediente,
        title=title,
        organo_contratacion=organo,
        source=source,
        region=region,
        status_code=status_code,
        is_cancelled_or_withdrawn=is_cancelled,
        procedure_code=procedure_code,
        contract_type_code=contract_type,
        contract_subtype_code=contract_subtype,
        first_cn_date=first_cn_date,
        first_perfil_cn_date=first_perfil_cn_date,
        atom_updated=updated_dt.isoformat(),
        pbl_sin_iva=pbl_sin_iva,
        pbl_con_iva=pbl_con_iva,
        vec=vec,
        cpv_codes=cpv_codes,
        deadline_date=deadline_date,
        deadline_time=deadline_time,
        link=link_href,
        lots=lots,
        notices=notices,
        documents=documents,
    )
    return record, updated_dt


def _extract_next_link(feed_el: etree._Element) -> str | None:
    for link_el in _children_by_name(feed_el, "link"):
        if link_el.get("rel") == "next" and link_el.get("href"):
            return link_el.get("href")
    return None


def ingest_atom_feed(
    client: SequentialHttpClient,
    *,
    root_url: str,
    source: str,
    target_date: date,
    tz_name: str = "Europe/Madrid",
    max_pages: int = 200,
) -> tuple[dict[str, TenderRecord], AtomIngestStats]:
    """Recorre un feed Atom CODICE secuencialmente por rel='next' y deduplica por atom:id."""
    tz = ZoneInfo(tz_name)
    stats = AtomIngestStats(source=source, root_url=root_url)
    deduped: dict[str, tuple[datetime, TenderRecord]] = {}

    current_url: str | None = root_url
    seen_urls: set[str] = set()
    buffer_pages_remaining: int | None = None

    while current_url and stats.pages_fetched < max_pages:
        if current_url in seen_urls:
            stats.stopped_reason = f"loop_detected:{current_url}"
            break
        seen_urls.add(current_url)

        is_root = stats.pages_fetched == 0
        filename_hint = None
        if not is_root:
            tail = urlparse(current_url).path.rsplit("/", 1)[-1]
            if tail:
                filename_hint = tail

        content, from_cache = client.get_bytes(
            current_url,
            source=source,
            validate_as="xml",
            immutable=not is_root,
            filename_hint=filename_hint,
        )
        stats.pages_fetched += 1
        if from_cache:
            stats.pages_from_cache += 1

        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        feed_el = etree.fromstring(content, parser=parser)

        page_updated_dates: list[datetime] = []
        for entry_el in _children_by_name(feed_el, "entry"):
            stats.raw_entries_seen += 1
            record, updated_dt = parse_atom_entry(entry_el, source=source, tz=tz)
            if updated_dt is not None:
                page_updated_dates.append(updated_dt)
                iso_upd = updated_dt.isoformat()
                if stats.min_updated_seen is None or iso_upd < stats.min_updated_seen:
                    stats.min_updated_seen = iso_upd
                if stats.max_updated_seen is None or iso_upd > stats.max_updated_seen:
                    stats.max_updated_seen = iso_upd
            if record is not None and updated_dt is not None:
                prev = deduped.get(record.atom_id)
                if prev is None or updated_dt > prev[0]:
                    deduped[record.atom_id] = (updated_dt, record)

        if buffer_pages_remaining is not None:
            buffer_pages_remaining -= 1
            if buffer_pages_remaining <= 0:
                stats.reached_cutoff = True
                stats.stopped_reason = "cutoff_plus_buffer"
                break

        if page_updated_dates:
            page_max_date = max(dt.date() for dt in page_updated_dates)
            if page_max_date < target_date and buffer_pages_remaining is None:
                # Descargar 1 página adicional de margen
                buffer_pages_remaining = 1

        next_url = _extract_next_link(feed_el)
        if not next_url:
            stats.stopped_reason = "end_of_feed"
            if page_updated_dates and max(dt.date() for dt in page_updated_dates) < target_date:
                stats.reached_cutoff = True
            break
        current_url = next_url
    else:
        if stats.pages_fetched >= max_pages:
            stats.stopped_reason = f"max_pages_reached:{max_pages}"

    records = {atom_id: pair[1] for atom_id, pair in deduped.items()}
    stats.unique_tenders = len(records)
    return records, stats
