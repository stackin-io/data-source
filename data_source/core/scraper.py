from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from tenacity import RetryCallState, Retrying, stop_after_attempt, wait_exponential

from data_source.config import Settings, get_settings
from data_source.core.browser import Browser
from data_source.core.downloader import Downloader
from data_source.core.index import build_context_feed, rebuild
from data_source.core.logger import configure as configure_logging
from data_source.core.logger import get_logger
from data_source.core.storage import LocalStorage, Storage
from data_source.core.unpack import maybe_unpack_zip
from data_source.exceptions import (
    AccessRestrictedError,
    DiscoveryError,
    ScraperError,
    TooFewItemsError,
    UnexpectedContentError,
)


@dataclass(frozen=True)
class ScrapeItem:
    """A discovered page/link the scraper wants to visit or download."""

    url: str
    kind: str
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Artifact:
    """A file the scraper decided to persist. Storage handles the actual write."""

    filename: str
    data: bytes
    content_type: str = "application/octet-stream"
    subpath: str = ""  # extra folder(s) under the context, e.g. "esquemas-xml-nfe-v4"
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class ItemRecord:
    """A row in the manifest.json — one per discovered item. Both local paths and
    public URLs are recorded so the manifest doubles as a sitemap."""

    slug: str
    title: str
    description: str
    published_at: str
    source_url: str
    folder: str
    folder_url: str = ""
    files: list[str] = field(default_factory=list)
    file_urls: list[str] = field(default_factory=list)
    downloaded_at: str = ""
    status: str = "pending"


@dataclass
class ScrapeResult:
    context: str
    discovered: int = 0
    persisted: int = 0
    skipped: int = 0
    failed: int = 0
    unavailable: int = 0
    paths: list[str] = field(default_factory=list)
    items: list[ItemRecord] = field(default_factory=list)


def _item_status(
    ok: bool, artifacts: list[Artifact], files: list[str], no_file: str = "no_file"
) -> str:
    """Manifest status of an extracted item.

    `ok` only when a file was written. `empty` when the source served 0 bytes,
    `no_file` when it served nothing that is a file (an HTML page, say). Both
    used to read `ok` with `files: []`, hiding links that are broken upstream.
    """
    if not ok:
        return "partial"
    if files:
        return "ok"
    return "empty" if artifacts else no_file


class BaseScraper(ABC):
    """Template Method — subclasses override discover() and extract().

    Base owns: browser lifecycle, retry, storage, logging, error containment.
    Subclasses own: what pages exist for this source, how each page turns into files.

    Set `uses_browser = False` on sources whose listing is server-rendered — the run
    then never starts Chrome and needs no driver in CI.

    `min_items` is the fewest items a healthy discovery returns. Fewer means the
    source changed or blocked us, and the run raises TooFewItemsError before the
    manifest is rewritten. Sources set it to about half their usual count.
    """

    context: str = ""
    uses_browser: bool = True
    min_items: int = 1

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        storage: Storage | None = None,
        browser: Browser | None = None,
        downloader: Downloader | None = None,
    ) -> None:
        if not self.context:
            raise ScraperError(f"{type(self).__name__}.context must be set")
        self._settings = settings or get_settings()
        self._storage = storage or LocalStorage(self._settings.output_dir)
        self._browser = browser or Browser(
            headless=self._settings.headless,
            timeout_s=self._settings.timeout_s,
            user_agent=self._settings.user_agent,
        )
        self._downloader = downloader or Downloader(
            timeout_s=self._settings.timeout_s,
            max_retries=self._settings.max_retries,
            retry_max_wait_s=self._settings.retry_max_wait_s,
            user_agent=self._settings.user_agent,
        )
        configure_logging(self._settings.log_level)
        self._log = get_logger(f"scraper.{self.context}")

    @abstractmethod
    def discover(self) -> Iterable[ScrapeItem]:
        """Return items to be extracted. Uses self._browser when the source is JS-heavy."""

    @abstractmethod
    def extract(self, item: ScrapeItem) -> Iterable[Artifact]:
        """Turn a discovered item into 0..N artifacts."""

    def on_item_error(self, item: ScrapeItem, exc: Exception) -> None:
        """Override to change per-item error behavior (retry, skip, abort)."""
        self._log.warning("scrape.item_failed", url=item.url, error=str(exc))

    def subpath_for(self, item: ScrapeItem) -> str:  # noqa: ARG002
        """Return the subpath under `context/` this item will populate.

        Used to skip work when the target folder is already populated. Default is
        empty (no skip). Subclasses that persist to slug-based folders should override
        this so skip-if-exists works before the network hit.
        """
        return ""

    def status_without_file(self, item: ScrapeItem) -> str:  # noqa: ARG002
        """Manifest status when extract() yielded nothing. Override to say why,
        e.g. `unchanged` for a source that only writes when its content moved."""
        return "no_file"

    def run(self, *, force: bool = False, min_items: int | None = None) -> ScrapeResult:
        """Scrape end-to-end. `min_items` overrides the class floor for this run."""
        floor = self.min_items if min_items is None else min_items
        started_at = datetime.now(tz=UTC)
        result = ScrapeResult(context=self.context)
        self._log.info("scrape.start", context=self.context, force=force)
        browser_ctx = self._browser if self.uses_browser else nullcontext()
        with browser_ctx, self._downloader:
            try:
                items = self._discover_with_retry(floor)
            except DiscoveryError as exc:
                self._log.error("scrape.discovery_failed", error=str(exc))
                raise
            except TooFewItemsError as exc:
                self._log.error(
                    "scrape.too_few_items",
                    context=self.context,
                    discovered=exc.found,
                    minimum=exc.minimum,
                )
                raise
            result.discovered = len(items)
            for item in items:
                record = self._new_record(item)
                sub = self.subpath_for(item)
                if not force and sub:
                    probe = f"{self.context}/{sub.strip('/')}"
                    if self._storage.has_files(probe):
                        result.skipped += 1
                        record.status = "skipped"
                        record.files = self._list_existing_files(probe)
                        record.folder = str(Path(self._settings.output_dir) / probe)
                        result.items.append(record)
                        self._log.info("scrape.skip_existing", url=item.url, subpath=sub)
                        continue
                try:
                    artifacts = list(self.extract(item))
                except AccessRestrictedError as exc:
                    result.skipped += 1
                    record.status = "restricted"
                    result.items.append(record)
                    self._log.warning("scrape.item_restricted", url=item.url, error=str(exc))
                    continue
                except UnexpectedContentError as exc:
                    result.unavailable += 1
                    record.status = "unavailable"
                    result.items.append(record)
                    self._log.warning("scrape.item_unavailable", url=item.url, error=str(exc))
                    continue
                except Exception as exc:
                    result.failed += 1
                    record.status = "failed"
                    result.items.append(record)
                    self.on_item_error(item, exc)
                    continue
                item_files: list[str] = []
                item_folder: str = ""
                item_ok = True
                for art in artifacts:
                    if not art.data:
                        self._log.warning("scrape.empty_file", url=item.url, filename=art.filename)
                        continue
                    try:
                        target_context = self.context
                        if art.subpath:
                            target_context = f"{self.context}/{art.subpath.strip('/')}"
                        path = self._storage.write_bytes(target_context, art.filename, art.data)
                        result.persisted += 1
                        result.paths.append(path)
                        item_files.append(path)
                        item_folder = str(Path(path).parent)
                        extracted = maybe_unpack_zip(path, logger=self._log)
                        if extracted:
                            result.paths.extend(extracted)
                            item_files.extend(extracted)
                    except Exception as exc:
                        result.failed += 1
                        item_ok = False
                        self._log.warning(
                            "scrape.persist_failed",
                            filename=art.filename,
                            error=str(exc),
                        )
                record.files = item_files
                record.folder = item_folder
                record.downloaded_at = datetime.now(tz=UTC).isoformat(timespec="seconds")
                record.status = _item_status(
                    item_ok, artifacts, item_files, self.status_without_file(item)
                )
                result.items.append(record)
        finished_at = datetime.now(tz=UTC)
        self._write_manifest(result, started_at=started_at, finished_at=finished_at)
        self._log.info(
            "scrape.done",
            context=self.context,
            discovered=result.discovered,
            persisted=result.persisted,
            skipped=result.skipped,
            failed=result.failed,
            unavailable=result.unavailable,
        )
        return result

    def _discover_with_retry(self, floor: int = 0) -> list[ScrapeItem]:
        """Retry discovery with backoff; a slow portal fails one attempt.

        A discovery below `floor` is retried too: a half-rendered page lists
        nothing without raising.
        """
        retrying = Retrying(
            reraise=True,
            stop=stop_after_attempt(max(1, self._settings.max_retries)),
            wait=wait_exponential(multiplier=1, min=1, max=self._settings.retry_max_wait_s),
            before_sleep=self._before_discovery_retry,
        )
        return retrying(lambda: self._checked(list(self._safe_discover()), floor))

    def _before_discovery_retry(self, state: RetryCallState) -> None:
        self._log.warning(
            "scrape.discovery_retry",
            attempt=state.attempt_number,
            error=str(state.outcome and state.outcome.exception()),
        )
        if not self.uses_browser:
            return

        try:
            self._browser.restart()
        except Exception as exc:
            self._log.warning("scrape.browser_restart_failed", error=str(exc))

    def _checked(self, items: list[ScrapeItem], floor: int) -> list[ScrapeItem]:
        if len(items) < floor:
            raise TooFewItemsError(self.context, len(items), floor)
        return items

    def _safe_discover(self) -> Iterable[ScrapeItem]:
        try:
            yield from self.discover()
        except Exception as exc:
            raise DiscoveryError(str(exc)) from exc

    def _new_record(self, item: ScrapeItem) -> ItemRecord:
        title = item.metadata.get("title", "")
        return ItemRecord(
            slug=self.subpath_for(item),
            title=title,
            description=item.metadata.get("description", title),
            published_at=item.metadata.get("published_at", ""),
            source_url=item.url,
            folder="",
        )

    def _list_existing_files(self, context: str) -> list[str]:
        settings_root = Path(self._settings.output_dir)
        folder = settings_root / context
        if not folder.exists():
            return []
        return sorted(str(p) for p in folder.rglob("*") if p.is_file() and p.name != ".gitkeep")

    def _write_manifest(
        self,
        result: ScrapeResult,
        *,
        started_at: datetime,
        finished_at: datetime,
    ) -> None:
        base_url = self._settings.public_base_url.rstrip("/")
        browse_url = self._settings.browse_base_url.rstrip("/")
        for r in result.items:
            r.file_urls = [self._to_public_url(base_url, p) for p in r.files]
            r.folder_url = self._to_public_url(browse_url, r.folder) if r.folder else ""

        manifest = {
            "context": result.context,
            "public_base_url": f"{base_url}/{result.context}",
            "browse_url": f"{browse_url}/{result.context}",
            "generated_at": finished_at.isoformat(timespec="seconds"),
            "started_at": started_at.isoformat(timespec="seconds"),
            "duration_s": round((finished_at - started_at).total_seconds(), 2),
            "totals": {
                "discovered": result.discovered,
                "persisted": result.persisted,
                "skipped": result.skipped,
                "failed": result.failed,
            },
            "items": [asdict(r) for r in result.items],
        }
        try:
            self._storage.write_text(
                result.context,
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            )
        except Exception as exc:
            self._log.warning("manifest.write_failed", error=str(exc))
            return

        history_context = result.context
        history_root = Path(self._settings.output_dir) / history_context
        history_path = history_root / "history.json"
        entry = {
            "started_at": manifest["started_at"],
            "generated_at": manifest["generated_at"],
            "duration_s": manifest["duration_s"],
            "totals": manifest["totals"],
        }
        history: list[dict] = []
        if history_path.exists():
            try:
                with history_path.open(encoding="utf-8") as fh:
                    loaded = json.load(fh)
                history = loaded if isinstance(loaded, list) else []
            except (OSError, json.JSONDecodeError):
                history = []
        history.append(entry)
        try:
            self._storage.write_text(
                history_context,
                "history.json",
                json.dumps(history, ensure_ascii=False, indent=2) + "\n",
            )
        except Exception as exc:
            self._log.warning("history.write_failed", error=str(exc))

        try:
            self._storage.write_text(
                result.context,
                "feed.xml",
                build_context_feed(self._settings, manifest),
            )
        except Exception as exc:
            self._log.warning("feed.write_failed", error=str(exc))
        try:
            rebuild(self._settings, feeds=False)
        except OSError as exc:
            self._log.warning("index.rebuild_failed", error=str(exc))

    def _to_public_url(self, base_url: str, local_path: str) -> str:
        try:
            rel = Path(local_path).resolve().relative_to(Path(self._settings.output_dir).resolve())
        except ValueError:
            return ""
        return f"{base_url}/{rel.as_posix()}"

    def download(self, url: str) -> bytes:
        """Convenience: use the shared Downloader (retry+backoff)."""
        return self._downloader.get(url)

    @property
    def browser(self) -> Browser:
        return self._browser

    @property
    def settings(self) -> Settings:
        return self._settings
