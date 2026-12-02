"""Cliente HTTP secuencial con caché en disco, reintentos y respeto estricto a PLACSP."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx
from lxml import etree

PLACSP_HOST = "contrataciondelestado.es"
PLACSP_UA = "curl/8.5.0"
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


class SequentialHttpClient:
    """Cliente HTTP síncrono, secuencial y con caché validada en disco."""

    def __init__(
        self,
        raw_dir: Path,
        timeout_seconds: float = 45.0,
        max_retries: int = 4,
        placsp_min_delay: float = 0.5,
    ) -> None:
        self.raw_dir = raw_dir
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.placsp_min_delay = placsp_min_delay
        self._last_placsp_request_ts: float = 0.0
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SequentialHttpClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _is_placsp(self, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return host == PLACSP_HOST or host.endswith(f".{PLACSP_HOST}")

    def _headers_for(self, url: str, extra_headers: dict[str, str] | None = None) -> dict[str, str]:
        ua = PLACSP_UA if self._is_placsp(url) else BROWSER_UA
        headers = {
            "User-Agent": ua,
            "Accept-Encoding": "gzip",
        }
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def _throttle_if_placsp(self, url: str) -> None:
        if not self._is_placsp(url):
            return
        now = time.monotonic()
        elapsed = now - self._last_placsp_request_ts
        if self._last_placsp_request_ts > 0 and elapsed < self.placsp_min_delay:
            time.sleep(self.placsp_min_delay - elapsed)

    def _cache_path(self, source: str, url: str, filename_hint: str | None = None) -> Path:
        source_dir = self.raw_dir / source
        source_dir.mkdir(parents=True, exist_ok=True)
        if filename_hint:
            safe_name = filename_hint.replace("/", "_")
        else:
            parsed = urlparse(url)
            tail = Path(parsed.path).name or "index"
            if parsed.query:
                q_hash = hashlib.sha256(parsed.query.encode("utf-8")).hexdigest()[:12]
                safe_name = f"{tail}_{q_hash}"
            else:
                safe_name = tail
        return source_dir / safe_name

    def _validate_payload(
        self, content: bytes, validate_as: Literal["xml", "json", "csv", "none"]
    ) -> None:
        if not content:
            raise ValueError("Payload vacío")
        if validate_as == "xml":
            parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
            etree.fromstring(content, parser=parser)
        elif validate_as == "json":
            json.loads(content.decode("utf-8"))
        elif validate_as == "csv":
            text = content.decode("utf-8-sig", errors="strict")
            if "\n" not in text and "," not in text and ";" not in text:
                raise ValueError("CSV inválido o truncado")

    def get_bytes(
        self,
        url: str,
        *,
        source: str,
        validate_as: Literal["xml", "json", "csv", "none"] = "none",
        immutable: bool = False,
        filename_hint: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[bytes, bool]:
        """Descarga bytes secuencialmente, validando y cacheando en data/raw/<source>/.

        Devuelve (contenido, from_cache).
        """
        cache_file = self._cache_path(source, url, filename_hint=filename_hint)
        if immutable and cache_file.exists():
            cached = cache_file.read_bytes()
            try:
                self._validate_payload(cached, validate_as)
                return cached, True
            except Exception:
                # Caché corrupta o inválida: se re-descarga
                cache_file.unlink(missing_ok=True)

        headers = self._headers_for(url, extra_headers=extra_headers)
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            self._throttle_if_placsp(url)
            try:
                if self._is_placsp(url):
                    self._last_placsp_request_ts = time.monotonic()
                resp = self._client.get(url, headers=headers)
                if resp.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"HTTP {resp.status_code} en {url}",
                        request=resp.request,
                        response=resp,
                    )
                resp.raise_for_status()
                content = resp.content
                self._validate_payload(content, validate_as)
                tmp_file = cache_file.with_suffix(cache_file.suffix + ".tmp")
                tmp_file.write_bytes(content)
                tmp_file.replace(cache_file)
                return content, False
            except (httpx.HTTPError, ValueError, etree.XMLSyntaxError, UnicodeDecodeError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = float(2**attempt)
                    time.sleep(backoff)
                    continue
                raise RuntimeError(
                    f"Fallo tras {self.max_retries + 1} intentos al descargar {url}: {exc}"
                ) from exc

        raise RuntimeError(f"Error inesperado descargando {url}: {last_exc}")
