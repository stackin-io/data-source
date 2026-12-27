from __future__ import annotations

import hashlib
import re
import ssl
import time
import unicodedata
from dataclasses import dataclass
from importlib import resources
from urllib.parse import unquote, urlparse

import certifi
import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from data_source.core.logger import get_logger
from data_source.exceptions import AccessRestrictedError, DownloadError, UnexpectedContentError

_CONTENT_TYPE_EXT = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/octet-stream": ".bin",
}

EXTRA_CA_FILES = ("isrg-root-yr-cross-x1.pem",)


def build_ssl_context() -> ssl.SSLContext:
    """Verifying context: certifi's roots plus the intermediates in `data_source/certs`."""
    ctx = ssl.create_default_context(cafile=certifi.where())
    certs = resources.files("data_source.certs")
    for name in EXTRA_CA_FILES:
        ctx.load_verify_locations(cadata=certs.joinpath(name).read_text(encoding="ascii"))
    return ctx


RESTRICTED_STATUSES = (401, 403)


def _is_restricted(exc: BaseException) -> bool:
    return (
        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in RESTRICTED_STATUSES
    )


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, UnexpectedContentError):
        return True

    return isinstance(exc, httpx.HTTPError) and not _is_restricted(exc)


_BINARY_EXTENSIONS = (".pdf", ".zip", ".xml", ".xsd", ".doc", ".docx")


def _check_body(url: str, filename: str, content_type: str, data: bytes) -> None:
    """Reject a body that is not the file its name or type promises."""
    name = filename.lower()
    expects_pdf = name.endswith(".pdf") or content_type == "application/pdf"

    if expects_pdf and not data.startswith(b"%PDF"):
        raise UnexpectedContentError(f"{url} is not a PDF (content-type {content_type})")

    if content_type == "text/html" and name.endswith(_BINARY_EXTENSIONS):
        raise UnexpectedContentError(f"{url} answered HTML for {filename}")


DOWNLOAD_ENDPOINT = "@@download/file"


def _has_download_endpoint(url: str) -> bool:
    """A `.pdf` link a CMS portal may answer with its HTML page instead of the file."""
    path = urlparse(url).path.lower()

    return path.endswith(".pdf") and DOWNLOAD_ENDPOINT not in path


def _download_endpoint(url: str) -> str:
    parsed = urlparse(url)

    return parsed._replace(path=f"{parsed.path.rstrip('/')}/{DOWNLOAD_ENDPOINT}").geturl()


@dataclass(frozen=True)
class DownloadedFile:
    data: bytes
    filename: str
    content_type: str
    last_modified: str = ""


class Downloader:
    """HTTP downloader with retry + exponential backoff and courtesy throttling."""

    def __init__(
        self,
        *,
        timeout_s: int = 30,
        max_retries: int = 3,
        retry_max_wait_s: int = 10,
        user_agent: str | None = None,
        throttle_ms: int = 750,
    ) -> None:
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._retry_max_wait_s = retry_max_wait_s
        self._throttle_s = throttle_ms / 1000.0
        headers = {"User-Agent": user_agent} if user_agent else {}
        self._client = httpx.Client(
            timeout=timeout_s,
            follow_redirects=True,
            headers=headers,
            verify=build_ssl_context(),
        )
        self._log = get_logger(__name__)
        self._last_request_at = 0.0

    def __enter__(self) -> Downloader:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._client.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._throttle_s:
            time.sleep(self._throttle_s - elapsed)
        self._last_request_at = time.monotonic()

    def fetch(self, url: str, *, title_hint: str | None = None) -> DownloadedFile:
        @retry(
            reraise=True,
            stop=stop_after_attempt(self._max_retries),
            wait=wait_exponential(multiplier=1, min=1, max=self._retry_max_wait_s),
            retry=retry_if_exception(_is_retryable),
        )
        def _do() -> tuple[httpx.Response, str, str]:
            try:
                return self._get(url, url, title_hint)
            except UnexpectedContentError as exc:
                if not _has_download_endpoint(url):
                    raise

                try:
                    return self._get(_download_endpoint(url), url, title_hint, keep_name=False)
                except (UnexpectedContentError, httpx.HTTPStatusError):
                    raise exc from None

        try:
            resp, content_type, filename = _do()
        except UnexpectedContentError as exc:
            raise UnexpectedContentError(f"failed to download {url}: {exc}") from exc
        except httpx.HTTPError as exc:
            error = AccessRestrictedError if _is_restricted(exc) else DownloadError
            raise error(f"failed to download {url}: {exc}") from exc

        return DownloadedFile(
            data=resp.content,
            filename=filename,
            content_type=content_type,
            last_modified=resp.headers.get("last-modified", ""),
        )

    def _get(
        self,
        request_url: str,
        name_url: str,
        title_hint: str | None,
        *,
        keep_name: bool = True,
    ) -> tuple[httpx.Response, str, str]:
        self._throttle()
        self._log.info("download.start", url=request_url)
        resp = self._client.get(request_url)
        resp.raise_for_status()
        content_type = (
            resp.headers.get("content-type", "application/octet-stream").split(";")[0].lower()
        )
        headers = resp.headers if keep_name else httpx.Headers()
        filename = self._resolve_filename(name_url, headers, title_hint, content_type)
        _check_body(request_url, filename, content_type, resp.content)

        return resp, content_type, filename

    def get(self, url: str) -> bytes:
        return self.fetch(url).data

    def _resolve_filename(
        self,
        url: str,
        headers: httpx.Headers,
        title_hint: str | None,
        content_type: str,
    ) -> str:
        cd = headers.get("content-disposition", "")
        name = _parse_content_disposition(cd)
        if name:
            return name

        path = urlparse(url).path
        tail = path.rsplit("/", 1)[-1] if path else ""
        if tail and "." in tail:
            return tail

        ext = _CONTENT_TYPE_EXT.get(content_type, "")
        if title_hint:
            slug = _slugify(title_hint)
            if not ext and tail:
                ext = ""
            return f"{slug}{ext or '.bin'}"

        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        return f"{digest}{ext or '.bin'}"

    @staticmethod
    def suggest_filename(url: str) -> str:
        path = urlparse(url).path
        name = path.rsplit("/", 1)[-1] if path else ""
        if name and "." in name:
            return name
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        return f"{digest}.bin"


_CD_STAR_RE = re.compile(r"filename\*\s*=\s*[^']*'[^']*'(?P<v>[^;]+)", re.IGNORECASE)
_CD_RE = re.compile(r'filename\s*=\s*"?(?P<v>[^";]+)"?', re.IGNORECASE)


def _parse_content_disposition(header: str) -> str | None:
    if not header:
        return None
    m = _CD_STAR_RE.search(header)
    if m:
        return unquote(m.group("v").strip())
    m = _CD_RE.search(header)
    if m:
        return m.group("v").strip()
    return None


def slugify(text: str, *, max_len: int = 120) -> str:
    """Lowercase ASCII slug from link text. Accents stripped (`ç`→`c`, `ã`→`a`),
    spaces→dashes, punctuation dropped, dashes collapsed."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    ascii_text = ascii_text.strip().lower()
    ascii_text = re.sub(r"\s+", "-", ascii_text)
    ascii_text = re.sub(r"[^a-z0-9.\-]+", "", ascii_text)
    ascii_text = re.sub(r"-{2,}", "-", ascii_text)
    ascii_text = ascii_text.strip(".-")
    return ascii_text[:max_len] or "file"


_slugify = slugify
