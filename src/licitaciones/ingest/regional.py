"""Conectores estructurados autonómicos: Cataluña (Socrata), Madrid (Atom) y Navarra (CKAN)."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlencode

from licitaciones.http_client import SequentialHttpClient
from licitaciones.ingest.placsp import AtomIngestStats, ingest_atom_feed
from licitaciones.models import LotRecord, TenderRecord

CATALUNYA_SOCRATA_URL = "https://analisi.transparenciacatalunya.cat/resource/ybgg-dgi6.json"
MADRID_ATOM_URL = "https://contratos-publicos.comunidad.madrid/feed/licitaciones2"
NAVARRA_CKAN_CSV_URL = (
    "https://datosabiertos.navarra.es/dataset/9299f0a6-755b-480c-b97a-78a51582db77"
    "/resource/dda1af7c-0dcd-4992-9852-ded6b1e7625d/download/contrataciones_anuncios.csv"
)

CAT_EXCLUDED_TYPES = {
    "contracte menor",
    "encàrrec",
    "encarrec",
    "consulta preliminar",
    "publicació agregada",
    "publicacio agregada",
}


@dataclass
class RegionalFetchStats:
    """Estadísticas de ingesta de conectores regionales."""

    source: str
    raw_rows: int = 0
    excluded_rows: int = 0
    tenders_extracted: int = 0


def _to_float(val: object) -> float | None:
    if val is None:
        return None
    text = str(val).strip()
    if not text:
        return None
    # Soporta formato español "12.345,67" o estándar "12345.67"
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _split_cpvs(raw: object) -> list[str]:
    """Divide códigos CPV concatenados (p. ej. separados por '||', ';' o ',')."""
    if raw is None:
        return []
    text = str(raw).strip()
    if not text:
        return []
    out: list[str] = []
    for chunk in text.split("||"):
        for sub in chunk.split(";"):
            for part in sub.split(","):
                code = part.strip()
                if code and code not in out:
                    out.append(code)
    return out


def _extract_socrata_url(val: object) -> str | None:
    if isinstance(val, dict):
        url = val.get("url")
        return str(url).strip() if url else None
    if isinstance(val, str):
        return val.strip() or None
    return None


def _is_cat_excluded(row: dict[str, object]) -> bool:
    for field_name in ("procediment", "tipus_contracte", "fase_publicacio", "denominacio"):
        val = str(row.get(field_name) or "").strip().lower()
        for excl in CAT_EXCLUDED_TYPES:
            if excl in val:
                return True
    return False


def fetch_catalunya_socrata(
    client: SequentialHttpClient,
    *,
    target_date: date,
) -> tuple[list[TenderRecord], RegionalFetchStats]:
    """Consulta Cataluña Socrata para data_publicacio_anunci en target_date y agrupa por expediente."""
    stats = RegionalFetchStats(source="catalunya_socrata")
    date_str = target_date.isoformat()
    where_clause = (
        f"data_publicacio_anunci >= '{date_str}T00:00:00.000' "
        f"AND data_publicacio_anunci <= '{date_str}T23:59:59.999'"
    )

    all_rows: list[dict[str, object]] = []
    offset = 0
    limit = 1000
    while True:
        params = urlencode(
            {
                "$where": where_clause,
                "$limit": limit,
                "$offset": offset,
                "$order": "codi_expedient ASC",
            }
        )
        url = f"{CATALUNYA_SOCRATA_URL}?{params}"
        content, _ = client.get_bytes(
            url,
            source="catalunya_socrata",
            validate_as="json",
            immutable=False,
            filename_hint=f"socrata_{date_str}_offset_{offset}.json",
        )
        page_rows = json.loads(content.decode("utf-8"))
        if not isinstance(page_rows, list) or not page_rows:
            break
        all_rows.extend(page_rows)
        if len(page_rows) < limit:
            break
        offset += limit

    stats.raw_rows = len(all_rows)

    grouped: dict[str, list[dict[str, object]]] = {}
    for row in all_rows:
        if _is_cat_excluded(row):
            stats.excluded_rows += 1
            continue
        codi = str(row.get("codi_expedient") or "").strip()
        if not codi:
            continue
        grouped.setdefault(codi, []).append(row)

    tenders: list[TenderRecord] = []
    for codi, rows in grouped.items():
        first = rows[0]
        title = str(first.get("objecte_contracte") or codi).strip()
        organo = str(first.get("nom_organ") or first.get("nom_ambit") or "Generalitat de Catalunya").strip()

        # En Socrata PSCP, *_1 o valor_estimat_expedient suelen representar totales de expediente
        pbl_sin_iva = _to_float(first.get("pressupost_licitacio_sense_1")) or _to_float(
            first.get("pressupost_licitacio_sense")
        )
        pbl_con_iva = _to_float(first.get("pressupost_licitacio_amb_1")) or _to_float(
            first.get("pressupost_licitacio_amb")
        )
        vec = _to_float(first.get("valor_estimat_expedient")) or _to_float(
            first.get("valor_estimat_contracte")
        )

        cpv_codes: list[str] = []
        lots: list[LotRecord] = []
        seen_lots: set[str] = set()

        for row in rows:
            row_cpvs = _split_cpvs(row.get("codi_cpv"))
            for cpv in row_cpvs:
                if cpv not in cpv_codes:
                    cpv_codes.append(cpv)

            num_lot = str(row.get("numero_lot") or "").strip()
            desc_lot = str(row.get("descripcio_lot") or "").strip()
            if num_lot or desc_lot:
                lot_id = num_lot or str(len(lots) + 1)
                if lot_id not in seen_lots:
                    seen_lots.add(lot_id)
                    lot_sin = _to_float(row.get("pressupost_licitacio_sense"))
                    lot_con = _to_float(row.get("pressupost_licitacio_amb"))
                    lot_vec = _to_float(row.get("valor_estimat_contracte"))
                    lots.append(
                        LotRecord(
                            lot_id=lot_id,
                            title=desc_lot or f"Lote {lot_id}",
                            pbl_sin_iva=lot_sin,
                            pbl_con_iva=lot_con,
                            vec=lot_vec,
                            cpv_codes=row_cpvs,
                        )
                    )

        link = _extract_socrata_url(first.get("enllac_publicacio"))
        url_json = _extract_socrata_url(first.get("url_json_licitacio"))

        deadline_raw = str(first.get("termini_presentacio_ofertes") or "").strip()
        deadline_date = deadline_raw[:10] if len(deadline_raw) >= 10 else None
        deadline_time = deadline_raw[11:19] if len(deadline_raw) >= 19 else None

        fase = str(first.get("fase_publicacio") or "").upper()
        is_cancelled = any(k in fase for k in ("ANUL", "DESIST", "RENUN"))

        tenders.append(
            TenderRecord(
                atom_id=f"catalunya:{codi}",
                expediente=codi,
                title=title,
                organo_contratacion=organo,
                source="catalunya_socrata",
                region="Cataluña",
                status_code=fase or None,
                is_cancelled_or_withdrawn=is_cancelled,
                procedure_code=str(first.get("procediment") or "").strip() or None,
                contract_type_code=str(first.get("tipus_contracte") or "").strip() or None,
                first_cn_date=date_str,
                first_perfil_cn_date=date_str,
                pbl_sin_iva=pbl_sin_iva,
                pbl_con_iva=pbl_con_iva,
                vec=vec,
                cpv_codes=cpv_codes,
                deadline_date=deadline_date,
                deadline_time=deadline_time,
                link=link,
                url_json_licitacio=url_json,
                lots=lots,
            )
        )

    stats.tenders_extracted = len(tenders)
    return tenders, stats


def fetch_madrid_atom(
    client: SequentialHttpClient,
    *,
    target_date: date,
    tz_name: str = "Europe/Madrid",
    max_pages: int = 200,
) -> tuple[dict[str, TenderRecord], AtomIngestStats]:
    """Reutiliza el parser Atom CODICE sobre el feed oficial de la Comunidad de Madrid."""
    return ingest_atom_feed(
        client,
        root_url=MADRID_ATOM_URL,
        source="madrid_atom",
        target_date=target_date,
        tz_name=tz_name,
        max_pages=max_pages,
    )


def fetch_navarra_ckan(
    client: SequentialHttpClient,
    *,
    target_date: date,
) -> tuple[list[TenderRecord], RegionalFetchStats]:
    """Descarga y cachea el CSV de Navarra CKAN extrayendo anuncios competitivos de target_date."""
    stats = RegionalFetchStats(source="navarra_ckan")
    date_ddmmyyyy = target_date.strftime("%d/%m/%Y")
    date_iso = target_date.isoformat()

    content, _ = client.get_bytes(
        NAVARRA_CKAN_CSV_URL,
        source="navarra_ckan",
        validate_as="csv",
        immutable=False,
        filename_hint="contrataciones_anuncios.csv",
    )
    text = content.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)

    tenders_by_exp: dict[str, TenderRecord] = {}
    for row in reader:
        stats.raw_rows += 1
        # Buscar columna de fecha de publicación
        pub_raw = ""
        for k, v in row.items():
            if not k:
                continue
            kl = k.strip().lower()
            if "fecha" in kl and ("public" in kl or "anuncio" in kl):
                pub_raw = (v or "").strip()
                if pub_raw:
                    break

        if not pub_raw:
            continue

        matches_date = pub_raw.startswith(date_ddmmyyyy) or pub_raw.startswith(date_iso)
        if not matches_date:
            continue

        # Normalizar claves en minúsculas para acceso flexible
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        proc = norm.get("procedimiento", "") or norm.get("tipo_procedimiento", "")
        tipo_anuncio = norm.get("tipo_anuncio", "") or norm.get("tipo", "")
        combined_type = f"{proc} {tipo_anuncio}".lower()
        if any(ex in combined_type for ex in ("menor", "encargo", "consulta preliminar", "previo")):
            stats.excluded_rows += 1
            continue

        expediente = (
            norm.get("numero_expediente")
            or norm.get("expediente")
            or norm.get("codigo_expediente")
            or norm.get("id_licitacion")
            or ""
        )
        if not expediente:
            continue

        title = norm.get("titulo") or norm.get("objeto") or norm.get("descripcion") or expediente
        organo = norm.get("organo_contratacion") or norm.get("entidad") or "Gobierno de Navarra"
        pbl_sin_iva = _to_float(
            norm.get("presupuesto_sin_iva") or norm.get("importe_licitacion_sin_iva") or norm.get("presupuesto")
        )
        pbl_con_iva = _to_float(
            norm.get("presupuesto_con_iva") or norm.get("importe_licitacion_con_iva")
        )
        vec = _to_float(norm.get("valor_estimado") or norm.get("vec"))
        cpv_raw = norm.get("cpv") or norm.get("codigos_cpv") or ""
        cpv_codes = [c.strip() for c in cpv_raw.replace(";", ",").split(",") if c.strip()]
        link = norm.get("enlace") or norm.get("url") or norm.get("url_detalle") or None

        is_cancelled = any(k in combined_type for k in ("anulad", "desist", "renunc"))

        if expediente not in tenders_by_exp:
            tenders_by_exp[expediente] = TenderRecord(
                atom_id=f"navarra:{expediente}",
                expediente=expediente,
                title=title,
                organo_contratacion=organo,
                source="navarra_ckan",
                region="Navarra",
                status_code=tipo_anuncio or None,
                is_cancelled_or_withdrawn=is_cancelled,
                procedure_code=proc or None,
                first_cn_date=date_iso,
                first_perfil_cn_date=date_iso,
                pbl_sin_iva=pbl_sin_iva,
                pbl_con_iva=pbl_con_iva,
                vec=vec,
                cpv_codes=cpv_codes,
                link=link,
            )

    tenders = list(tenders_by_exp.values())
    stats.tenders_extracted = len(tenders)
    return tenders, stats
