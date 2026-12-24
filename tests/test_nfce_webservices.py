import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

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
