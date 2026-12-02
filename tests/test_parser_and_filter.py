"""Pruebas unitarias para el parser XML CODICE y el filtrado de Fase 2."""

from __future__ import annotations

from zoneinfo import ZoneInfo

from lxml import etree

from licitaciones.ingest.placsp import parse_atom_entry
from licitaciones.ingest.regional import _split_cpvs
from licitaciones.models import AuditCandidate, LotRecord, TenderRecord
from licitaciones.phase2 import _expand_tender_to_candidates, evaluate_candidate, match_tech_prefilter

TZ = ZoneInfo("Europe/Madrid")


def _wrap_entry(body_xml: str) -> etree._Element:
    xml = f"""
    <entry xmlns="http://www.w3.org/2005/Atom"
           xmlns:cac-place-ext="urn:dgpe:names:draft:codice-place-ext:schema:xsd:CommonAggregateComponents-2"
           xmlns:cbc-place-ext="urn:dgpe:names:draft:codice-place-ext:schema:xsd:CommonBasicComponents-2"
           xmlns:cac="urn:dgpe:names:draft:codice:schema:xsd:CommonAggregateComponents-2"
           xmlns:cbc="urn:dgpe:names:draft:codice:schema:xsd:CommonBasicComponents-2">
        {body_xml}
    </entry>
    """
    return etree.fromstring(xml.encode("utf-8"))


def test_codice_lot_isolation_and_parent_budget() -> None:
    """El presupuesto y CPV del padre no deben contaminarse con los de los lotes."""
    entry = _wrap_entry(
        """
        <id>https://contrataciondelestado.es/sindicacion/licitaciones/123</id>
        <updated>2026-11-24T10:15:00+01:00</updated>
        <title>Desarrollo de portal web y suministro</title>
        <link href="https://contrataciondelestado.es/wps/portal/exp123"/>
        <cac-place-ext:ContractFolderStatus>
            <cbc:ContractFolderID>EXP-2026-123</cbc:ContractFolderID>
            <cbc-place-ext:ContractFolderStatusCode>PUB</cbc-place-ext:ContractFolderStatusCode>
            <cac-place-ext:LocatedContractingParty>
                <cac:Party>
                    <cac:PartyName><cbc:Name>Ayuntamiento de Prueba</cbc:Name></cac:PartyName>
                </cac:Party>
            </cac-place-ext:LocatedContractingParty>
            <cac:ProcurementProject>
                <cbc:Name>Desarrollo de portal web y equipamiento</cbc:Name>
                <cac:BudgetAmount>
                    <cbc:EstimatedOverallContractAmount>120000.00</cbc:EstimatedOverallContractAmount>
                    <cbc:TotalAmount>121000.00</cbc:TotalAmount>
                    <cbc:TaxExclusiveAmount>100000.00</cbc:TaxExclusiveAmount>
                </cac:BudgetAmount>
                <cac:RequiredCommodityClassification>
                    <cbc:ItemClassificationCode>72400000</cbc:ItemClassificationCode>
                </cac:RequiredCommodityClassification>
            </cac:ProcurementProject>
            <cac:ProcurementProjectLot>
                <cbc:ID>1</cbc:ID>
                <cac:ProcurementProject>
                    <cbc:Name>Lote 1: Portal web municipal</cbc:Name>
                    <cac:BudgetAmount>
                        <cbc:EstimatedOverallContractAmount>40000.00</cbc:EstimatedOverallContractAmount>
                        <cbc:TotalAmount>48400.00</cbc:TotalAmount>
                        <cbc:TaxExclusiveAmount>40000.00</cbc:TaxExclusiveAmount>
                    </cac:BudgetAmount>
                    <cac:RequiredCommodityClassification>
                        <cbc:ItemClassificationCode>72413000</cbc:ItemClassificationCode>
                    </cac:RequiredCommodityClassification>
                </cac:ProcurementProject>
            </cac:ProcurementProjectLot>
            <cac:ProcurementProjectLot>
                <cbc:ID>2</cbc:ID>
                <cac:ProcurementProject>
                    <cbc:Name>Lote 2: Suministro de impresoras</cbc:Name>
                    <cac:BudgetAmount>
                        <cbc:EstimatedOverallContractAmount>60000.00</cbc:EstimatedOverallContractAmount>
                        <cbc:TotalAmount>72600.00</cbc:TotalAmount>
                        <cbc:TaxExclusiveAmount>60000.00</cbc:TaxExclusiveAmount>
                    </cac:BudgetAmount>
                    <cac:RequiredCommodityClassification>
                        <cbc:ItemClassificationCode>30232110</cbc:ItemClassificationCode>
                    </cac:RequiredCommodityClassification>
                </cac:ProcurementProject>
            </cac:ProcurementProjectLot>
        </cac-place-ext:ContractFolderStatus>
        """
    )
    rec, _ = parse_atom_entry(entry, source="placsp_643", tz=TZ)
    assert rec is not None
    assert rec.pbl_sin_iva == 100000.0
    assert rec.pbl_con_iva == 121000.0
    assert rec.vec == 120000.0
    assert rec.cpv_codes == ["72400000"]
    assert len(rec.lots) == 2
    assert rec.lots[0].pbl_sin_iva == 40000.0
    assert rec.lots[0].cpv_codes == ["72413000"]
    assert rec.lots[1].pbl_sin_iva == 60000.0


def test_doc_cn_first_date_rectification_and_cancellation() -> None:
    """min(IssueDate) de DOC_CN detecta rectificaciones previas y marca ANUL/DES."""
    entry = _wrap_entry(
        """
        <id>https://contrataciondelestado.es/sindicacion/licitaciones/456</id>
        <updated>2026-11-24T12:00:00+01:00</updated>
        <title>Plataforma digital</title>
        <cac-place-ext:ContractFolderStatus>
            <cbc:ContractFolderID>EXP-456</cbc:ContractFolderID>
            <cbc-place-ext:ContractFolderStatusCode>ANUL</cbc-place-ext:ContractFolderStatusCode>
            <cac:ProcurementProject>
                <cbc:Name>Plataforma digital ciudadana</cbc:Name>
            </cac:ProcurementProject>
            <cac-place-ext:ValidNoticeInfo>
                <cbc-place-ext:NoticeTypeCode>DOC_CN</cbc-place-ext:NoticeTypeCode>
                <cac-place-ext:AdditionalPublicationStatus>
                    <cbc-place-ext:PublicationMediaName>Perfil del Contratante</cbc-place-ext:PublicationMediaName>
                    <cac-place-ext:AdditionalPublicationDocumentReference>
                        <cbc:IssueDate>2026-11-20</cbc:IssueDate>
                    </cac-place-ext:AdditionalPublicationDocumentReference>
                </cac-place-ext:AdditionalPublicationStatus>
            </cac-place-ext:ValidNoticeInfo>
            <cac-place-ext:ValidNoticeInfo>
                <cbc-place-ext:NoticeTypeCode>DOC_CN</cbc-place-ext:NoticeTypeCode>
                <cac-place-ext:AdditionalPublicationStatus>
                    <cbc-place-ext:PublicationMediaName>Perfil del Contratante</cbc-place-ext:PublicationMediaName>
                    <cac-place-ext:AdditionalPublicationDocumentReference>
                        <cbc:IssueDate>2026-11-24</cbc:IssueDate>
                    </cac-place-ext:AdditionalPublicationDocumentReference>
                </cac-place-ext:AdditionalPublicationStatus>
            </cac-place-ext:ValidNoticeInfo>
        </cac-place-ext:ContractFolderStatus>
        """
    )
    rec, _ = parse_atom_entry(entry, source="placsp_643", tz=TZ)
    assert rec is not None
    assert rec.first_cn_date == "2026-11-20"
    assert rec.is_cancelled_or_withdrawn is True


def test_budget_lots_iva_flag_and_galicia_anomaly() -> None:
    """Evalúa lotes independientes, flag >70k con IVA y anomalía 1.21x de Galicia."""
    tender = TenderRecord(
        atom_id="t-1",
        expediente="EXP-LOT-1",
        title="Servicios TIC municipales",
        organo_contratacion="Concello",
        source="placsp_643",
        region="PLACSP (Estatal/Adheridas)",
        pbl_sin_iva=120000.0,
        pbl_con_iva=145200.0,
        lots=[
            LotRecord(
                lot_id="1",
                title="Desarrollo de aplicación web",
                pbl_sin_iva=62000.0,
                pbl_con_iva=75020.0,
                vec=62000.0,
                cpv_codes=["72200000"],
            ),
            LotRecord(
                lot_id="2",
                title="Suministro de ordenadores portátiles",
                pbl_sin_iva=30000.0,
                pbl_con_iva=36300.0,
                vec=30000.0,
                cpv_codes=["30213100"],
            ),
        ],
    )
    cands = [
        evaluate_candidate(c, max_budget=70000.0, safety_budget_buffer=85000.0)
        for c in _expand_tender_to_candidates(tender)
    ]
    assert cands[0].decision == "selected"
    assert "Lote 1" in cands[0].flags
    assert "⚠️ >70k con IVA" in cands[0].flags
    assert cands[1].decision == "discarded"

    # Anomalía Galicia: TaxExclusiveAmount = 72600 (~1.21 * 60000 VEC)
    galicia_cand = AuditCandidate(
        candidate_id="gal-1",
        atom_id="gal-1",
        expediente="EXP-GAL-1",
        title="Plataforma digital de turismo",
        organo_contratacion="Xunta de Galicia",
        region="Galicia",
        source="placsp_1044",
        pbl_sin_iva=72600.0,
        pbl_con_iva=None,
        vec=60000.0,
        cpv_codes=["72212000"],
    )
    gal_eval = evaluate_candidate(galicia_cand, max_budget=70000.0, safety_budget_buffer=85000.0)
    assert "Galicia: posible importe con IVA en XML" in gal_eval.flags
    assert gal_eval.budget_band == "within_budget"
    assert gal_eval.decision == "selected"


def test_multilingual_boundaries_and_sanitaria_guard() -> None:
    """Garantiza que 'sanitaria' no dispare \\bIA\\b y que se filtren licencias/hardware/I+D."""
    matched_sanitaria, _ = match_tech_prefilter(
        "Servicio de limpieza sanitaria en centro de salud", None, ["90910000"]
    )
    assert matched_sanitaria is False

    matched_ia, reasons_ia = match_tech_prefilter(
        "Asistente virtual basado en IA generativa", None, []
    )
    assert matched_ia is True
    assert "kw:IA" in reasons_ia

    matched_eu, _ = match_tech_prefilter(
        "Udalaren webgunea berritzea eta adimen artifiziala", None, []
    )
    assert matched_eu is True

    # Exclusión licencia pura
    lic_cand = AuditCandidate(
        candidate_id="lic-1",
        atom_id="lic-1",
        expediente="EXP-LIC",
        title="Renovación de licencias Microsoft 365",
        organo_contratacion="Diputación",
        region="PLACSP (Estatal/Adheridas)",
        source="placsp_643",
        pbl_sin_iva=25000.0,
        cpv_codes=["48000000"],
    )
    lic_eval = evaluate_candidate(lic_cand, max_budget=70000.0, safety_budget_buffer=85000.0)
    assert lic_eval.decision == "discarded"
    assert "licencias" in (lic_eval.discard_reason or "").lower()

    # Exclusión I+D CPV 73 sin software/IA
    rd_cand = AuditCandidate(
        candidate_id="rd-1",
        atom_id="rd-1",
        expediente="EXP-RD",
        title="Investigación agronómica de cultivos de secano",
        organo_contratacion="Instituto Agrario",
        region="PLACSP (Estatal/Adheridas)",
        source="placsp_643",
        pbl_sin_iva=45000.0,
        cpv_codes=["73100000"],
    )
    rd_eval = evaluate_candidate(rd_cand, max_budget=70000.0, safety_budget_buffer=85000.0)
    assert rd_eval.decision == "discarded"
    assert "I+D" in (rd_eval.discard_reason or "")

    # Regresión: suscripción de licencias en catalán, SaaS cerrado, megafonía y fibra
    for title, cpv in [
        ("Subscripció de llicències del programari BIMcollab", ["48000000"]),
        ("Suministro en modalidad SAAS de la aplicación de nóminas A3NNUVA", ["72000000"]),
        ("Suministro e instalación del sistema de megafonía.", ["48900000"]),
        ("Londres - Linea Internet Fibra y Firewall Protección de Red", ["72000000"]),
    ]:
        c = AuditCandidate(
            candidate_id=title[:10],
            atom_id=title[:10],
            expediente="EXP-REG",
            title=title,
            organo_contratacion="Ente",
            region="PLACSP (Estatal/Adheridas)",
            source="placsp_643",
            pbl_sin_iva=20000.0,
            cpv_codes=cpv,
        )
        ev = evaluate_candidate(c, max_budget=70000.0, safety_budget_buffer=85000.0)
        assert ev.decision == "discarded", f"Debía descartarse: {title}"


def test_split_cpvs_and_audited_regressions() -> None:
    """Regresión: CPVs '||', Galicia L0, FGC analítica web, ebooks y Mobility Lab."""
    assert _split_cpvs("72212220-7||48983000-2||72212220-7") == [
        "72212220-7",
        "48983000-2",
    ]

    # Galicia lote único L0 sin presupuesto propio hereda del padre y aplica anomalía 1.21x
    gal_l0 = TenderRecord(
        atom_id="gal-l0",
        expediente="PcPG/2026/829652",
        title="AMT-2027-0009: Contratación del suministro de las suscripciones del software comercial para la textualización y el dictado Invox",
        organo_contratacion="AMTEGA",
        source="placsp_1044",
        region="Galicia",
        status_code="PUB",
        pbl_sin_iva=29040.0,
        vec=24000.0,
        cpv_codes=["48000000"],
        lots=[LotRecord(lot_id="0", title="L0 - AMT-2027-0009: Invox")],
    )
    gal_cands = [
        evaluate_candidate(c, max_budget=70000.0, safety_budget_buffer=85000.0)
        for c in _expand_tender_to_candidates(gal_l0)
    ]
    assert len(gal_cands) == 1
    assert "Lote 0" not in gal_cands[0].flags
    assert "Galicia: posible importe con IVA en XML" in gal_cands[0].flags
    assert gal_cands[0].decision == "discarded"
    assert "licencias" in (gal_cands[0].discard_reason or "").lower()

    # FGC analítica web/app/e-commerce debe seleccionarse
    fgc = AuditCandidate(
        candidate_id="fgc-550",
        atom_id="fgc-550",
        expediente="CONTR/2026/0000000550",
        title="Servei d’analítica de rendiment de llocs web, aplicacions i botigues en línia dels negocis turístics d'FGC",
        organo_contratacion="Ferrocarrils de la Generalitat de Catalunya",
        region="Cataluña",
        source="catalunya_socrata",
        status_code="ANUNCI DE LICITACIÓ",
        pbl_sin_iva=30000.0,
        pbl_con_iva=36300.0,
        vec=36000.0,
        cpv_codes=["79342000-3"],
    )
    fgc_ev = evaluate_candidate(fgc, max_budget=70000.0, safety_budget_buffer=85000.0)
    assert fgc_ev.tech_prefilter_match is True
    assert fgc_ev.decision == "selected"

    # Club de lectura con 'para su desarrollo' NO debe anular la exclusión de licencias
    ebooks = AuditCandidate(
        candidate_id="mad-ebooks",
        atom_id="mad-ebooks",
        expediente="300/2026/00590",
        title="Contrato de suministro de una plataforma para la gestión de clubs de lectura virtuales y las licencias de ebooks necesarias para su desarrollo",
        organo_contratacion="Ayuntamiento de Madrid",
        region="PLACSP (Estatal/Adheridas)",
        source="placsp_643",
        status_code="PUB",
        pbl_sin_iva=28820.96,
        cpv_codes=["30211300"],
    )
    ebooks_ev = evaluate_candidate(ebooks, max_budget=70000.0, safety_budget_buffer=85000.0)
    assert ebooks_ev.tech_prefilter_match is True
    assert ebooks_ev.decision == "discarded"
    assert "licencias" in (ebooks_ev.discard_reason or "").lower()

    # CPV 7934* comunicación/difusión con entorno digital accesorio entra en auditoría y se descarta
    mobility = AuditCandidate(
        candidate_id="eus-2026-02",
        atom_id="eus-2026-02",
        expediente="2026-02",
        title="Contratación del servicio integral de comunicación, difusión y gestión del entorno digital de Mobility Lab Vitoria-Gasteiz, incluyendo la comunicación y diseminación de los proyectos del Programa del Espacio de Datos.",
        organo_contratacion="Fundación Mobility Lab",
        region="País Vasco",
        source="placsp_1044",
        status_code="PUB",
        pbl_sin_iva=42000.0,
        cpv_codes=["79340000"],
    )
    mobility_ev = evaluate_candidate(mobility, max_budget=70000.0, safety_budget_buffer=85000.0)
    assert mobility_ev.tech_prefilter_match is True
    assert mobility_ev.decision == "discarded"
    assert "comunicación/marketing" in (mobility_ev.discard_reason or "").lower()
