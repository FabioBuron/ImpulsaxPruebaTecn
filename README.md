# Licitaciones Públicas España — Pipeline Estructurado + Extracción de Pliegos

Pipeline parametrizable en Python (`uv`) para descubrir, conciliar, filtrar y analizar licitaciones públicas competitivas en España desde fuentes oficiales estructuradas (**PLACSP 643/1044** + conectores autonómicos) y extraer los 4 bloques clave directamente de los pliegos (PCAP/PPT).

## Entregables Finales (`2026-11-24`, `< 70.000 €` PBL sin IVA, `web-software-ia`)

- **Informe completo (listo para PDF)**: [informe_licitaciones_2026-11-24.md](./output/2026-11-24/informe_licitaciones_2026-11-24.md)
- **Resumen ejecutivo CSV (UTF-8 BOM)**: [licitaciones_2026-11-24.csv](./output/2026-11-24/licitaciones_2026-11-24.csv)
- **Datos estructurados JSON**: [licitaciones_2026-11-24.json](./output/2026-11-24/licitaciones_2026-11-24.json)

## Resumen de Resultados (`2026-11-24`)

- **620 expedientes competitivos** conciliados (`954` unidades con lotes) mediante `PLACSP 643`, `PLACSP 1044` y cruces autonómicos nativos (`Cataluña Socrata/PSCP`, `Madrid Atom`, `Navarra CKAN`), excluyendo contratos menores, encargos, consultas preliminares y `PRE`.
- **5 licitaciones/lotes finales incluidos** con suma de baremo `100/100`, coherencia de IVA (`21 %`) y citas de cláusula/página validadas (`006_26001719` marcada con `⚠️ >70k con IVA`; `CONMIX-0310/2026`; `CONTR/2026/0000000550`; y `2026000129/SERV/HAC` Lote 1 y Lote 2).
- **2 exclusiones documentadas tras lectura de PPT**: `PR-2027-50` (BPO manual sin desarrollo ni IA) y `310/26` (renovación de licencias DocuWare con bolsa de horas accesoria sin desarrollo a medida).

## Comandos Rápidos

```bash
uv sync                                                      # Instalar dependencias
uv run pytest -q                                             # Ejecutar batería de tests

# Ejecución por fases (parametrizable con --date, --max-budget, --topic, --tz)
uv run licitaciones phase1 --date 2026-11-24
uv run licitaciones phase2 --date 2026-11-24 --max-budget 70000 --topic web-software-ia
uv run licitaciones phase3 --date 2026-11-24 --approved --exclude 067-26 --include 310/26
uv run licitaciones phase4 --date 2026-11-24
```

## Documentación Técnica

- [SPECS.md](./SPECS.md): especificación funcional, fuentes oficiales y reglas de validación por fase.
- [AGENTS.md](./AGENTS.md): guía operativa, protocolo HTTP con PLACSP, política anti-CAPTCHA y gate humano obligatorio.
