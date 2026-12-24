import json
import unittest
from pathlib import Path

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
