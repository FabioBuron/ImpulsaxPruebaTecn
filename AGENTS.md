# AGENTS.md — Guía Operativa para Agentes

## 1. Arquitectura y Estructura del Repositorio

- [SPECS.md](file:///home/fabio/projects/licitaciones/SPECS.md): fuente de verdad funcional y técnica del proyecto. Léela antes de modificar cualquier fase.
- `src/licitaciones/`: código fuente Python (`>=3.11`, gestionado con `uv`).
  - `config.py`: parámetros de ejecución (`--date`, `--max-budget`, `--budget-buffer`, `--topic`, `--tz` y `LICIT_*`).
  - `models.py`: esquemas Pydantic de licitaciones, lotes, documentos, auditoría y ficha final.
  - `http_client.py`: cliente HTTP secuencial con compresión `gzip`, cacheo en disco y reintentos con backoff.
  - `ingest/placsp.py`: parser XML CODICE Atom (`PLACSP 643`, `PLACSP 1044`, `Madrid Atom`).
  - `ingest/regional.py`: conectores estructurados autonómicos (`Cataluña Socrata`, `Madrid Atom`, `Navarra CKAN`).
  - `phase1.py`, `phase2.py`, `phase3.py`, `phase4.py`, `cli.py`.
- `data/raw/`: caché cruda inmutable de feeds XML/JSON/CSV y pliegos descargados.
- `data/processed/<date>/`: salidas intermedias JSON y tablas Markdown de auditoría.
- `output/<date>/`: entregables finales (`informe_licitaciones_<date>.md`, `licitaciones_<date>.json`, `licitaciones_<date>.csv`).
- `tests/`: pruebas unitarias con `pytest`.

## 2. Comandos del Proyecto

```bash
uv sync                                        # Instalar/sincronizar dependencias
uv run pytest -q                               # Ejecutar batería de tests
uv run licitaciones phase1 --date 2026-11-24   # Fase 1: ingesta y conciliación
uv run licitaciones phase2 --date 2026-11-24   # Fase 2: filtrado + tablas de auditoría
```

## 3. Reglas Operativas Obligatorias (Guardrails)

1. **Vías estructuradas antes que HTML**: usar siempre `PLACSP 643/1044` y APIs/feeds autonómicos (`Socrata`, `Atom`, `CKAN`) para descubrir y conciliar licitaciones. Reservar el acceso web/documental solo para descargar los pliegos de las candidatas aprobadas en Fase 3.
2. **Protocolo HTTP estricto con PLACSP (`contrataciondelestado.es`)**:
   - Enviar siempre `User-Agent: curl/8.5.0` y `Accept-Encoding: gzip` (sin ello, devuelve página de bloqueo o timeouts).
   - **Prohibida la concurrencia** contra PLACSP: 1 sola petición secuencial cada vez, con pausa mínima de `0.5 s` entre páginas y backoff exponencial ante errores transitorios.
   - No lanzar `HEAD` sobre archivos `.zip` de PLACSP.
   - Validar el parseo XML antes de dar por bueno un fichero cacheado en `data/raw/`.
3. **Política anti-CAPTCHA (Galicia)**:
   - `contratosdegalicia.gal` protege la descarga de pliegos con Google reCAPTCHA v3.
   - **NUNCA** intentar resolver, simular ni evadir el CAPTCHA. Registrar el bloqueo, conservar los metadatos XML/portal disponibles y pedir al usuario la aportación manual del PDF si la licitación fue seleccionada.
4. **Gate Humano Obligatorio entre Fase 2 y Fase 3**:
   - **NUNCA** iniciar la descarga de pliegos (Fase 3) sin que el usuario haya auditado y aprobado las dos tablas generadas en Fase 2 (Seleccionadas y Descartadas tecnológicas con su motivo).
5. **Integridad XML CODICE en lotes y fechas**:
   - Leer el presupuesto y CPV del expediente únicamente en el hijo directo `cac:ProcurementProject` de `ContractFolderStatus` (nunca iterando recursivamente sobre `ProcurementProjectLot`).
   - Calcular la fecha de primera publicación usando `min(IssueDate)` de `ValidNoticeInfo` con `NoticeTypeCode == "DOC_CN"`.
   - Conservar licitaciones publicadas el `target_date` que figuren hoy como anuladas/desistidas marcándolas como `[ANULADA/DESISTIDA]`.
6. **Cero alucinaciones e idioma en Fases 3 y 4**:
   - Todo el análisis y los entregables deben redactarse en **castellano** (traduciendo pliegos en catalán, euskera o gallego), pero manteniendo **literales** `numero_expediente`, `organo_contratacion` y el título original si aporta claridad.
   - Cada dato de los 4 bloques (en especial fórmulas matemáticas del precio y criterios de anormalidad/baja temeraria) debe salir literalmente del PCAP/PPT con referencia de documento y página/cláusula. Si no aparece, escribir `No consta en pliegos`.
