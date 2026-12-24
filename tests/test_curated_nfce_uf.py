import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlparse

DATA = Path(__file__).resolve().parent.parent / "data" / "curated"
UFS = {
    "AC",
    "AL",
    "AM",
    "AP",
    "BA",
    "CE",
    "DF",
    "ES",
    "GO",
    "MA",
    "MG",
    "MS",
    "MT",
    "PA",
    "PB",
    "PE",
    "PI",
    "PR",
    "RJ",
    "RN",
    "RO",
    "RR",
    "RS",
    "SC",
    "SE",
    "SP",
    "TO",
}


HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


def _assert_url(case, value, schemes, row):
    parsed = urlparse(value)

    case.assertIn(parsed.scheme, schemes, row)
    case.assertTrue(parsed.hostname and HOST.match(parsed.hostname), row)
    case.assertFalse(any(ch.isspace() for ch in value), row)


def _latest(pattern):
    found = sorted(DATA.glob(pattern))

    if not found:
        raise AssertionError(f"nothing matches data/curated/{pattern}")

    return found[-1]


def _load(pattern):
    path = _latest(pattern)
    return path, json.loads(path.read_text(encoding="utf-8"))


class _Header(unittest.TestCase):
    pattern = ""

    def test_says_curated_and_not_official(self):
        if not self.pattern:
            self.skipTest("base class")

        path, data = _load(self.pattern)

        self.assertIs(data["curated"], True)
        self.assertIs(data["official"], False)
        self.assertIn("not official", data["notes"])
        self.assertEqual(path.parent.name, data["reviewed_at"])


class TestQrCodeUrls(_Header):
    pattern = "nfce-uf/*/nfce-qrcode-urls.json"

    def test_every_uf_and_environment_once(self):
        _, data = _load(self.pattern)
        keys = [(row["uf"], row["ambiente"]) for row in data["entries"]]

        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual({uf for uf, _ in keys}, UFS)
        self.assertEqual({amb for _, amb in keys}, {"producao", "homologacao"})

    def test_a_value_has_a_source_and_a_null_is_unconfirmed(self):
        _, data = _load(self.pattern)

        for row in data["entries"]:
            for field in ("qrcode", "url_chave"):
                value = row["qrcode_url" if field == "qrcode" else "url_chave"]

                if value is None:
                    self.assertEqual(row[f"{field}_status"], "unconfirmed", row)
                    self.assertIsNone(row[f"{field}_source"], row)
                else:
                    self.assertEqual(row[f"{field}_status"], "confirmed", row)
                    self.assertTrue(row[f"{field}_source"], row)

    def test_values_are_urls_and_sources_are_https_pages(self):
        _, data = _load(self.pattern)

        for row in data["entries"]:
            for field, key in (("qrcode", "qrcode_url"), ("url_chave", "url_chave")):
                if row[key] is not None:
                    _assert_url(self, row[key], {"http", "https"}, row)
                    _assert_url(self, row[f"{field}_source"], {"https"}, row)

    def test_url_check_rejects_missing_scheme_and_repository_paths(self):
        for bad in (
            "www.fazenda.pr.gov.br/nfce/qrcode?",
            "data/nfe/informes-tecnicos/2025-06-11_informe",
            "http://",
            "https://localhost/x",
        ):
            with self.assertRaises(AssertionError, msg=bad):
                _assert_url(self, bad, {"http", "https"}, bad)

        with self.assertRaises(AssertionError):
            _assert_url(self, "http://nfce.sefaz.ce.gov.br/x", {"https"}, "row")


class TestUfRules(_Header):
    pattern = "nfce-uf/*/nfce-uf-rules.json"

    def test_every_uf_once_with_a_source_when_confirmed(self):
        _, data = _load(self.pattern)

        self.assertEqual(sorted(row["uf"] for row in data["entries"]), sorted(UFS))

        for row in data["entries"]:
            if row["cancel_status"] == "confirmed":
                self.assertTrue(row["source"], row)
                self.assertLessEqual(row["cancel_minutes"], data["national"]["cancel_minutes"], row)
            else:
                self.assertIsNone(row["cancel_minutes"], row)


class TestXmlRetention(_Header):
    pattern = "xml-retention/*/xml-retention.json"

    def test_every_entry_cites_a_provision(self):
        _, data = _load(self.pattern)

        for row in data["entries"]:
            self.assertTrue(row["dispositivo"] and row["source"] and row["quote"], row)
