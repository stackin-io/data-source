from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from data_source.core.scraper import Artifact, BaseScraper, ScrapeItem
from data_source.exceptions import DiscoveryError

SVRS_SERVICES_URL = "https://dfe-portal.svrs.rs.gov.br/Nfce/Servicos"
SVRS_MAP_URL = "https://dfe-portal.svrs.rs.gov.br/Nfce/MapaAutorizadores"
MG_SERVICES_URL = "https://portalsped.fazenda.mg.gov.br/spedmg/nfce/web-services/"

FOLDER_SUFFIX = "nfce-webservices"
TABLE_FILENAME = "nfce-webservices.json"

UFS = 27
SVRS_AUTHORIZERS = ("AM", "GO", "MS", "MT", "PR", "RS", "SP", "SVRS")
CORE_SERVICES = (
    "NFeAutorizacao",
    "NFeRetAutorizacao",
    "NFeConsultaProtocolo",
    "NFeStatusServico",
    "NFeInutilizacao",
    "RecepcaoEvento",
)
PAGE_FOOTER = "Voltar ao topo da página"

AMBIENTES = {"produção": "producao", "homologação": "homologacao"}

MG_SERVICES = {
    "Recepção Evento": "RecepcaoEvento",
    "Consulta": "NFeConsultaProtocolo",
    "Status Serviço": "NFeStatusServico",
    "Inutilização": "NFeInutilizacao",
    "Autorização": "NFeAutorizacao",
    "Retorno Autorização": "NFeRetAutorizacao",
}

MG_CONSULTAS = {
    "QRCode": "qrcode",
    "Consulta por chave (Portal)": "url_chave",
}

CAPTION = re.compile(r"^(?P<name>.+?)\s*\((?P<code>[A-Z]+)\)\s*-\s*(?P<ambiente>\S+)$")


class NFCeWebServicesScraper(BaseScraper):
    """NFC-e (model 65) web services per UF and the authorizer each UF uses.

    Reads the SVRS NFC-e portal (service tables and authorizer map) and the
    MG portal, which the SVRS tables do not cover. One JSON; a new folder is
    written only when the content hash moves.
    """

    context = "nfce/webservices"
    uses_browser = False
    min_items = 1

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._payload: dict[str, Any] = {}

    def discover(self) -> Iterable[ScrapeItem]:
        authorizers = parse_authorizer_map(self.download(SVRS_MAP_URL))
        services = parse_svrs_services(self.download(SVRS_SERVICES_URL))
        mg_services, mg_consultas = parse_mg_services(self.download(MG_SERVICES_URL))
        self._log.info(
            "nfce.webservices.parsed",
            ufs=len(authorizers),
            svrs_rows=len(services),
            mg_rows=len(mg_services),
        )

        if len(authorizers) != UFS:
            raise DiscoveryError(
                f"parsed {len(authorizers)} UFs from {SVRS_MAP_URL}, expected {UFS}"
            )

        self._payload = {
            "authorizers": authorizers,
            "services": services + mg_services,
            "consultas": mg_consultas,
        }
        digest = payload_sha256(self._payload)
        today = datetime.now(tz=UTC).date().isoformat()
        latest = _latest_folder(Path(self._settings.output_dir) / self.context)
        subpath = f"{today}_{FOLDER_SUFFIX}"

        if latest is not None and _stored_sha256(latest / TABLE_FILENAME) == digest:
            subpath = latest.name

        yield ScrapeItem(
            url=SVRS_SERVICES_URL,
            kind="download",
            metadata={
                "title": "NFC-e — web services por UF",
                "description": (
                    "Autorizador de cada UF e endereços dos web services da NFC-e (modelo 65) "
                    "em produção e homologação, da SVRS e da SEF/MG."
                ),
                "published_at": subpath.split("_", 1)[0],
                "source": SVRS_SERVICES_URL,
                "sha256": digest,
                "subpath": subpath,
            },
        )

    def subpath_for(self, item: ScrapeItem) -> str:
        return item.metadata["subpath"]

    def extract(self, item: ScrapeItem) -> Iterable[Artifact]:
        payload = {
            "sources": [SVRS_MAP_URL, SVRS_SERVICES_URL, MG_SERVICES_URL],
            "model": "65",
            "sha256": item.metadata["sha256"],
            "generated_at": datetime.now(tz=UTC).isoformat(timespec="seconds"),
            **self._payload,
        }
        yield Artifact(
            filename=TABLE_FILENAME,
            data=json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
            content_type="application/json",
            subpath=self.subpath_for(item),
            metadata=item.metadata,
        )


def parse_authorizer_map(raw: bytes) -> list[dict[str, str]]:
    """One row per UF from the `mapaAutorizadores` array of the SVRS map."""
    text = raw.decode("utf-8", errors="replace")
    match = re.search(r"var\s+mapaAutorizadores\s*=\s*(\[.*?\]);", text, re.S)

    if match is None:
        raise DiscoveryError(f"no mapaAutorizadores array in {SVRS_MAP_URL}")

    rows = [
        {
            "uf": entry["SiglaUf"],
            "cuf": str(entry["CodUf"]),
            "autorizador": entry["TipoAutorizador"],
            "source": SVRS_MAP_URL,
        }
        for entry in json.loads(match.group(1))
    ]

    return sorted(rows, key=lambda row: row["uf"])


def parse_svrs_services(raw: bytes) -> list[dict[str, str | None]]:
    """One row per service of every table captioned `<name> (<code>) - <ambiente>`.

    Fails unless every authorizer has exactly one table per environment and each
    table lists the core services with an http URL.
    """
    soup = BeautifulSoup(raw, "html.parser")
    rows: list[dict[str, str | None]] = []
    seen: set[tuple[str, str]] = set()

    for table in soup.find_all("table"):
        caption = table.find("caption")
        match = CAPTION.match(_clean(caption.get_text(" ") if caption else ""))

        if match is None:
            continue

        ambiente = AMBIENTES.get(match["ambiente"].lower(), match["ambiente"].lower())
        key = (match["code"], ambiente)

        if key in seen:
            raise DiscoveryError(f"duplicate table {key} in {SVRS_SERVICES_URL}")

        seen.add(key)
        table_rows = _svrs_table_rows(table, match["code"], ambiente)
        missing = [name for name in CORE_SERVICES if name not in {r["servico"] for r in table_rows}]

        if missing:
            raise DiscoveryError(f"table {key} in {SVRS_SERVICES_URL} lacks services {missing}")

        rows.extend(table_rows)

    expected = {(code, ambiente) for code in SVRS_AUTHORIZERS for ambiente in AMBIENTES.values()}

    if seen != expected:
        raise DiscoveryError(
            f"parsed {len(seen)} service tables from {SVRS_SERVICES_URL}, "
            f"expected {len(expected)}; missing {sorted(expected - seen)}, "
            f"unexpected {sorted(seen - expected)}"
        )

    return rows


def _svrs_table_rows(table: Any, code: str, ambiente: str) -> list[dict[str, str | None]]:
    rows: list[dict[str, str | None]] = []

    for tr in table.find_all("tr"):
        cells = [_clean(td.get_text(" ")) for td in tr.find_all("td")]

        if not cells or cells == [PAGE_FOOTER]:
            continue

        if len(cells) < 4 or not cells[3].startswith("http"):
            raise DiscoveryError(
                f"malformed row {cells} in table ({code}, {ambiente}) of {SVRS_SERVICES_URL}"
            )

        rows.append(
            {
                "autorizador": code,
                "ambiente": ambiente,
                "servico": cells[1],
                "versao": cells[2] or None,
                "url": cells[3],
                "source": SVRS_SERVICES_URL,
            }
        )

    return rows


def parse_mg_services(raw: bytes) -> tuple[list[dict[str, str | None]], list[dict[str, str]]]:
    """Services and consultation URLs of the two MG tables, production first.

    The MG page has no version column, so `versao` is null.
    """
    soup = BeautifulSoup(raw, "html.parser")
    tables = soup.find_all("table")

    if len(tables) != 2:
        raise DiscoveryError(f"found {len(tables)} tables in {MG_SERVICES_URL}, expected 2")

    services: list[dict[str, str | None]] = []
    consultas: list[dict[str, str]] = []

    for ambiente, table in zip(("producao", "homologacao"), tables, strict=True):
        for tr in table.find_all("tr"):
            cells = [_clean(td.get_text(" ")) for td in tr.find_all("td")]

            if len(cells) != 2 or not cells[1].startswith("http"):
                continue

            label, url = cells

            if label in MG_SERVICES:
                services.append(
                    {
                        "autorizador": "MG",
                        "ambiente": ambiente,
                        "servico": MG_SERVICES[label],
                        "versao": None,
                        "url": url,
                        "source": MG_SERVICES_URL,
                    }
                )
            elif label in MG_CONSULTAS:
                consultas.append(
                    {
                        "uf": "MG",
                        "ambiente": ambiente,
                        "tipo": MG_CONSULTAS[label],
                        "url": url,
                        "source": MG_SERVICES_URL,
                    }
                )

    if len(services) != 2 * len(MG_SERVICES):
        raise DiscoveryError(f"parsed {len(services)} MG services from {MG_SERVICES_URL}")

    return services, consultas


def payload_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clean(value: str) -> str:
    return " ".join(value.split())


def _latest_folder(root: Path) -> Path | None:
    folders = sorted(p for p in root.glob(f"*_{FOLDER_SUFFIX}") if p.is_dir())
    return folders[-1] if folders else None


def _stored_sha256(path: Path) -> str:
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("sha256", ""))
    except (OSError, ValueError):
        return ""
