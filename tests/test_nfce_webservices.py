import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from bs4 import BeautifulSoup

from data_source.config import Settings
from data_source.core.storage import LocalStorage
from data_source.exceptions import DiscoveryError
from data_source.scrapers import REGISTRY
from data_source.scrapers.nfce_webservices import (
    MG_SERVICES_URL,
    SVRS_MAP_URL,
    SVRS_SERVICES_URL,
    NFCeWebServicesScraper,
    parse_authorizer_map,
    parse_mg_services,
    parse_svrs_services,
)

FIXTURES = Path(__file__).parent / "fixtures"
SERVICES = (FIXTURES / "svrs_nfce_servicos.html").read_bytes()
MAP = (FIXTURES / "svrs_nfce_mapa_autorizadores.html").read_bytes()
MG = (FIXTURES / "mg_nfce_web_services.html").read_bytes()


class TestParseMap(unittest.TestCase):
    def test_every_uf_with_its_authorizer(self):
        rows = parse_authorizer_map(MAP)

        self.assertEqual(len(rows), 27)
        by_uf = {row["uf"]: row["autorizador"] for row in rows}
        self.assertEqual(by_uf["SP"], "PROPRIO")
        self.assertEqual(by_uf["BA"], "SVRS")
        self.assertEqual({row["cuf"] for row in rows if row["uf"] == "MG"}, {"31"})

    def test_page_without_the_array_is_a_discovery_error(self):
        with self.assertRaises(DiscoveryError):
            parse_authorizer_map(b"<html></html>")


class TestParseSvrsServices(unittest.TestCase):
    def test_reads_both_environments_of_each_authorizer(self):
        rows = parse_svrs_services(SERVICES)

        authorizers = {row["autorizador"] for row in rows}
        self.assertEqual(authorizers, {"AM", "GO", "MS", "MT", "PR", "RS", "SP", "SVRS"})
        self.assertEqual({row["ambiente"] for row in rows}, {"producao", "homologacao"})
        row = next(
            r
            for r in rows
            if r["autorizador"] == "SVRS"
            and r["ambiente"] == "producao"
            and r["servico"] == "NFeAutorizacao"
        )
        self.assertEqual(row["versao"], "4.00")
        self.assertEqual(
            row["url"], "https://nfce.svrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx"
        )

    def test_too_few_tables_is_a_discovery_error(self):
        with self.assertRaises(DiscoveryError):
            parse_svrs_services(b"<html><table></table></html>")

    def test_fixture_has_the_sixteen_tables(self):
        rows = parse_svrs_services(SERVICES)

        self.assertEqual(len({(r["autorizador"], r["ambiente"]) for r in rows}), 16)

    def test_a_lost_table_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        next(t for t in soup.find_all("table") if t.find("caption")).decompose()

        with self.assertRaisesRegex(DiscoveryError, "expected 16"):
            parse_svrs_services(str(soup).encode())

    def test_a_renamed_caption_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        caption = next(c for c in soup.find_all("caption") if "(SP) - Homologa" in c.get_text())
        caption.string = "SEFAZ São Paulo (SP) - Teste"

        with self.assertRaisesRegex(DiscoveryError, "SP"):
            parse_svrs_services(str(soup).encode())

    def test_a_duplicated_table_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        table = next(t for t in soup.find_all("table") if t.find("caption"))
        table.insert_after(BeautifulSoup(str(table), "html.parser"))

        with self.assertRaisesRegex(DiscoveryError, "duplicate"):
            parse_svrs_services(str(soup).encode())

    def test_a_table_without_rows_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        table = next(t for t in soup.find_all("table") if t.find("caption"))

        for tr in table.find_all("tr"):
            tr.decompose()

        with self.assertRaisesRegex(DiscoveryError, "lacks services"):
            parse_svrs_services(str(soup).encode())

    def test_a_table_missing_a_core_service_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        table = next(t for t in soup.find_all("table") if t.find("caption"))
        row = next(tr for tr in table.find_all("tr") if "NFeStatusServico" in tr.get_text())
        row.decompose()

        with self.assertRaisesRegex(DiscoveryError, "NFeStatusServico"):
            parse_svrs_services(str(soup).encode())

    def test_a_row_with_too_few_cells_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        table = next(t for t in soup.find_all("table") if t.find("caption"))
        row = next(tr for tr in table.find_all("tr") if "NFeAutorizacao" in tr.get_text())

        for td in row.find_all("td")[3:]:
            td.decompose()

        with self.assertRaisesRegex(DiscoveryError, "malformed row"):
            parse_svrs_services(str(soup).encode())

    def test_a_row_with_a_url_without_http_is_a_discovery_error(self):
        soup = BeautifulSoup(SERVICES, "html.parser")
        table = next(t for t in soup.find_all("table") if t.find("caption"))
        row = next(tr for tr in table.find_all("tr") if "NFeAutorizacao" in tr.get_text())
        row.find_all("td")[3].string = "indisponivel"

        with self.assertRaisesRegex(DiscoveryError, "malformed row"):
            parse_svrs_services(str(soup).encode())


class TestParseMg(unittest.TestCase):
    def test_services_and_consultation_urls(self):
        services, consultas = parse_mg_services(MG)

        self.assertEqual(len(services), 12)
        self.assertTrue(all(row["versao"] is None for row in services))
        auth = next(
            r
            for r in services
            if r["ambiente"] == "homologacao" and r["servico"] == "NFeAutorizacao"
        )
        self.assertEqual(
            auth["url"], "https://hnfce.fazenda.mg.gov.br/nfce/services/NFeAutorizacao4"
        )
        chave = {(c["ambiente"], c["tipo"]): c["url"] for c in consultas}
        self.assertEqual(
            chave[("producao", "url_chave")], "https://portalsped.fazenda.mg.gov.br/portalnfce"
        )
        self.assertEqual(
            chave[("homologacao", "url_chave")], "https://hportalsped.fazenda.mg.gov.br/portalnfce"
        )


class TestScraper(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        pages = {SVRS_SERVICES_URL: SERVICES, SVRS_MAP_URL: MAP, MG_SERVICES_URL: MG}
        downloader = MagicMock()
        downloader.__enter__.return_value = downloader
        downloader.get.side_effect = lambda url: pages[url]
        self.scraper = NFCeWebServicesScraper(
            settings=Settings(output_dir=self.root, max_retries=1),
            storage=LocalStorage(self.root),
            browser=MagicMock(),
            downloader=downloader,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_registered(self):
        self.assertIs(REGISTRY["nfce/webservices"], NFCeWebServicesScraper)

    def test_run_writes_one_table_and_skips_an_unchanged_day(self):
        self.scraper.run()
        [table] = list(
            (self.root / "nfce/webservices").glob("*_nfce-webservices/nfce-webservices.json")
        )
        payload = json.loads(table.read_text(encoding="utf-8"))

        self.assertEqual(payload["model"], "65")
        self.assertEqual(len(payload["authorizers"]), 27)
        self.assertIn("MG", {row["autorizador"] for row in payload["services"]})

        result = self.scraper.run()

        self.assertEqual(result.skipped, 1)


class TestScraperKeepsLastGoodFolder(unittest.TestCase):
    def test_incomplete_page_publishes_nothing_and_keeps_the_previous_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages = {SVRS_SERVICES_URL: SERVICES, SVRS_MAP_URL: MAP, MG_SERVICES_URL: MG}
            downloader = MagicMock()
            downloader.__enter__.return_value = downloader
            downloader.get.side_effect = lambda url: pages[url]
            scraper = NFCeWebServicesScraper(
                settings=Settings(output_dir=root, max_retries=1),
                storage=LocalStorage(root),
                browser=MagicMock(),
                downloader=downloader,
            )
            scraper.run()
            before = sorted(p.name for p in (root / "nfce/webservices").iterdir())
            soup = BeautifulSoup(SERVICES, "html.parser")
            next(t for t in soup.find_all("table") if t.find("caption")).decompose()
            pages[SVRS_SERVICES_URL] = str(soup).encode()

            with self.assertRaises(DiscoveryError):
                list(scraper.discover())

            self.assertEqual(before, sorted(p.name for p in (root / "nfce/webservices").iterdir()))
