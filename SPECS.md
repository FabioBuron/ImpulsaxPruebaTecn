# SPECS.md — Especificación del Pipeline de Licitaciones Públicas

## 1. Objetivo y Parámetros Configurables

Extraer, filtrar y analizar en castellano las licitaciones públicas competitivas publicadas en España en una fecha objetivo que cumplan un límite presupuestario y un ámbito temático configurable, extrayendo sus 4 bloques informativos directamente de los pliegos oficiales (PCAP y PPT).

### Configuración por defecto (Objetivo actual)
| Parámetro | Variable de entorno | Flag CLI | Valor por defecto |
| :--- | :--- | :--- | :--- |
| Fecha de primera publicación | `LICIT_DATE` | `--date` | `2026-11-24` |
| Zona horaria de corte | `LICIT_TZ` | `--tz` | `Europe/Madrid` |
| Presupuesto máximo (PBL sin IVA) | `LICIT_MAX_BUDGET` | `--max-budget` | `70000` (estricto `< 70.000 €`) |
| Margen de preselección pre-PCAP | `LICIT_BUDGET_BUFFER` | `--budget-buffer` | `85000` (para auditoría y anomalías XML) |
| Ámbito temático | `LICIT_TOPIC` | `--topic` | `web-software-ia` |

---

## 2. Fuentes Oficiales Estructuradas (Prioridad sobre HTML)

| Fuente | Cobertura | Endpoint / Formato | Pliegos (PCAP/PPT) en fuente |
| :--- | :--- | :--- | :--- |
| **PLACSP Perfiles (`sindicacion_643`)** | AGE + 11 CCAA adheridas (Aragón, Asturias, Baleares, Canarias, Cantabria, CLM, CyL, Extremadura, La Rioja, Murcia, C. Valenciana) + Ceuta/Melilla + entes locales | Atom XML CODICE (`https://contrataciondelestado.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom`) | Sí (~88% con `LegalDocumentReference` / `TechnicalDocumentReference`) |
| **PLACSP Agregadas (`sindicacion_1044`)** | 6 CCAA con plataforma propia: Cataluña, País Vasco, Andalucía, Madrid, Galicia y Navarra (sin menores) | Atom XML CODICE (`https://contrataciondelestado.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores.atom`) | Parcial: sí en CAT/MAD/EUS; ausente en AND/GAL/NAV. `TotalAmount` vacío. |
| **Cataluña (PSCP / Socrata)** | Generalitat y entes locales catalanes | JSON SODA API (`https://analisi.transparenciacatalunya.cat/resource/ybgg-dgi6.json`) + `url_json_licitacio` | Sí (`plecsDeClausulesAdministratives`, `plecsDePrescripcionsTecniques`) |
| **Comunidad de Madrid** | Comunidad de Madrid y entes adscritos | Atom XML CODICE (`https://contratos-publicos.comunidad.madrid/feed/licitaciones2`) | Sí (PDF directos) |
| **Navarra (CKAN)** | Gobierno de Navarra y entes forales | CSV (`https://datosabiertos.navarra.es/dataset/9299f0a6-755b-480c-b97a-78a51582db77/resource/dda1af7c-0dcd-4992-9852-ded6b1e7625d/download/contrataciones_anuncios.csv`) | No en CSV; descarga GET directa en `mtoGeneraDocumento.aspx?DOA=...&DOL=...` |
| **País Vasco (KontratazioA)** | Gobierno Vasco, diputaciones y entes vascos | Vía `PLACSP 1044` (y portal Open Data Euskadi) | Sí en `PLACSP 1044` |
| **Andalucía (PDC/SiREC)** | Junta de Andalucía y entes adscritos | Descubrimiento vía `PLACSP 1044` (+ RSS `pdc-front-publico/feed/rssPublicadas`) | No en `1044`; resolución puntual en Fase 3 sobre `pdc-front-publico` |
| **Galicia (CPG)** | Xunta de Galicia y entes adscritos | Descubrimiento vía `PLACSP 1044` (+ RSS `abertos.xunta.gal`) | No en `1044`. Descarga protegida por Google reCAPTCHA v3 (**no evadir**) |

---

## 3. Reglas por Fases

### Fase 1 — Ingesta Estructurada y Conciliación
1. **Ventana anti-pérdidas**: recorrer `PLACSP 643`, `PLACSP 1044` y `Madrid Atom` secuencialmente vía `rel="next"` desde hoy hacia atrás hasta que una página tenga `max(atom:updated) < target_date 00:00:00`, descargando **1 página adicional de margen**. Cachear en `data/raw/` solo tras validar el XML.
2. **Deduplicación**: agrupar por `<atom:id>` conservando la revisión con `<atom:updated>` más reciente.
3. **Regla estricta de fecha**: incluir solo licitaciones cuya **primera publicación del anuncio de licitación (`DOC_CN`)** en `ValidNoticeInfo` (`min(IssueDate)` de los `DOC_CN`) sea exactamente `target_date` (`Europe/Madrid`).
   - Excluir rectificaciones o ampliaciones de expedientes cuya primera `DOC_CN` sea anterior a `target_date`.
   - Registrar en el informe de conciliación cualquier caso límite donde un anuncio DOUE fuera un día antes y el primer `DOC_CN` en Perfil del Contratante sea `target_date`.
4. **Exclusiones obligatorias**:
   - Excluir **contratos menores**, **encargos a medios propios**, **consultas preliminares de mercado** y **anuncios previos sin licitación (`status_code == "PRE"`)**. Documentar esta exclusión en la nota metodológica final.
5. **Estado actual (`[ANULADA/DESISTIDA]`)**:
   - Si una licitación publicada por primera vez el `target_date` consta hoy como anulada, desistida o renunciada (`ANUL`, `DES`, `REN`), **mantenerla** etiquetada de forma visible como `[ANULADA/DESISTIDA]` para garantizar el cuadre del 100 % con las publicaciones del día.
6. **Conciliación autonómica**:
   - Cruzar `PLACSP 1044` con Cataluña Socrata (filtrando `Contracte menor`, `Encàrrec`, `Consulta preliminar`, `Publicació agregada`), Madrid Atom y Navarra CKAN.
   - Enriquecer lotes, importes con IVA y `url_json_licitacio` en Cataluña, añadir cualquier licitación competitiva no agregada a tiempo en `1044`, y guardar `data/processed/<date>/all_published_tenders.json` + `reconciliation_report.json`.

### Fase 2 — Filtrado por Importe, Lotes y Temática + Gate de Auditoría
1. **Expansión por lotes**:
   - Si no tiene lotes -> evaluar el expediente completo.
   - Si tiene `ProcurementProjectLot` -> evaluar cada lote de forma independiente (heredando expediente, órgano, enlace y pliegos del padre).
   - Si el expediente total supera `70.000 €` pero un lote específico tiene **PBL sin IVA `< 70.000 €`** y encaja en la temática, **incluir ese lote** identificando claramente número y título de lote.
2. **Corte presupuestario (`< 70.000 €` PBL sin IVA)**:
   - Corte estricto: `PBL sin IVA < max_budget` (`70.000 €`).
   - Guardar y mostrar siempre **PBL sin IVA**, **PBL con IVA** y **VEC**.
   - Si `PBL sin IVA < 70.000 €` pero **PBL con IVA >= 70.000 €** (o estimado `+21% >= 70.000 €` cuando falte `TotalAmount`), **incluir** y marcar con `⚠️ >70k con IVA`.
   - **Anomalía Galicia**: si en Galicia `TaxExclusiveAmount > EstimatedOverallContractAmount` en ratio `~1.21x`, marcar `Galicia: posible importe con IVA en XML` y usar `VEC` como referencia provisional hasta revisar el PCAP.
3. **Fronteras temáticas (`web-software-ia`)**:
   - **Prefiltro de alto recall multilingüe** (`es`, `ca`, `eu`, `gl`, `en`): CPV `72*`, `48*`, `73*` (o `302*` si concurre palabra clave) **OR** regex de términos de desarrollo web, software, apps, plataformas digitales, datos, analítica, IA o automatización (usando límites estrictos de palabra para `\bIA\b` en mayúsculas y frases completas, sin falsos positivos dentro de otras palabras).
   - **Incluir**: desarrollo web o software a medida, mantenimiento evolutivo/correctivo de aplicaciones/portales, implantación y personalización de plataformas (CMS, ERP, CRM, portales, sedes electrónicas), apps móviles, proyectos de datos, analítica, IA y automatización (RPA, chatbots, ML/LLM).
   - **Excluir**: compra o renovación pura de licencias comerciales estándar (Microsoft 365, Adobe, antivirus, SaaS cerrado sin desarrollo/personalización), hardware puro, soporte microinformático físico, telecomunicaciones/conectividad o I+D ajeno al software/IA.
4. **GATE OBLIGATORIO DE AUDITORÍA HUMANA**:
   - Generar `phase2_selected.json`, `phase2_discarded_audit.json` y `phase2_audit_tables.md`.
   - Mostrar al usuario:
     - **Tabla 1 (Seleccionadas)** con flags (`[ANULADA/DESISTIDA]`, `⚠️ >70k con IVA`, `Lote X`, etc.).
     - **Tabla 2 (Descartadas tecnológicas)** incluyendo descartes temáticos `< 70k`, licitaciones tech en banda `70k–85k` o sin importe, con su **motivo exacto**.
   - **Detenerse aquí antes de descargar pliegos (Fase 3) hasta aprobación del usuario.**

### Fase 3 — Descarga y Extracción Documental de Pliegos (Tras aprobación)
1. Descargar PCAP, PPT y anexos relevantes únicamente de las licitaciones aprobadas en `data/raw/pliegos/<date>/<expediente_sanitizado>/`.
2. Usar conectores directos (XML `PLACSP`, `url_json_licitacio` / `descarrega-document` en Cataluña, PDF en Madrid, Euskadi en `1044`, detalle en Andalucía, `mtoGeneraDocumento.aspx` en Navarra).
3. **Política anti-CAPTCHA (Galicia)**: nunca evadir Google reCAPTCHA v3 en `contratosdegalicia.gal`. Conservar metadatos estructurados, marcar como bloqueado por reCAPTCHA y solicitar el PDF manual al usuario.
4. Extraer texto y tablas con `pymupdf` (`fitz`) + `pdfplumber`, `python-docx` para DOCX y lectura visual si un PDF carece de capa de texto.

### Fase 4 — Extracción de los 4 Bloques, Validación y Entregables
1. **Datos básicos obligatorios**: `numero_expediente` (literal), `organo_contratacion` (literal), `titulo` (castellano + original si difiere), `lote` (si aplica), `enlace_directo`, `estado`, `ccaa_plataforma`.
2. **4 Bloques sacados directamente de PCAP/PPT** (citando documento/página/cláusula):
   - **Qué piden**: objeto y trabajos concretos en **3–4 líneas**.
   - **Cuánto pagan**: importe **sin IVA** y **con IVA**, **VEC**, duración, prórrogas y forma de pago.
   - **Baremo**: tabla `Criterio | Puntos | Cómo se calcula`, incluyendo de forma explícita la **fórmula matemática del precio** y el **criterio de anormalidad / baja temeraria** (fórmula/umbral del PCAP o remisión al art. 85 RGLCAP).
   - **Cierre**: fecha y hora exacta (`Europe/Madrid`) y medio/lugar de presentación.
3. **Validación**: comprobar suma de puntos del baremo, coherencia de IVA/IGIC y confirmación final `< 70.000 €` sin IVA. Si algún dato no aparece en pliegos, indicar `No consta en pliegos`.
4. **Entregables en castellano (`output/<date>/`)**:
   - `informe_licitaciones_<date>.md`: limpio y listo para exportar a PDF, con nota metodológica (exclusión de contratos menores), tabla resumen ejecutiva arriba y fichas detalladas de los 4 bloques debajo.
   - `licitaciones_<date>.json`: datos estructurados completos + citas de origen.
   - `licitaciones_<date>.csv`: tabla resumen ejecutiva (UTF-8 con BOM).
