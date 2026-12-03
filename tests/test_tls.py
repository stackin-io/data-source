import hashlib
import ssl
import unittest
from importlib import resources
from unittest.mock import patch

from data_source.core.downloader import EXTRA_CA_FILES, Downloader, build_ssl_context

_ROOT_YR_CROSS_SHA256 = "072639d0b140d5bffae16ad9c3f6cc6086040621f51ee61a6d46a8915c07cf76"


def _subject(cert: dict) -> dict:
    return {k: v for rdn in cert["subject"] for k, v in rdn}


def _issuer(cert: dict) -> dict:
    return {k: v for rdn in cert["issuer"] for k, v in rdn}


class TestSslContext(unittest.TestCase):
    def test_verifies_certificates_and_hostnames(self):
        ctx = build_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_loads_the_root_yr_cross_signed_by_isrg_root_x1(self):
        certs = build_ssl_context().get_ca_certs()
        cross = [
            c
            for c in certs
            if _subject(c).get("commonName") == "Root YR"
            and _issuer(c).get("commonName") == "ISRG Root X1"
        ]
        self.assertEqual(len(cross), 1)

    def test_keeps_the_certifi_roots(self):
        names = {_subject(c).get("commonName") for c in build_ssl_context().get_ca_certs()}
        self.assertIn("ISRG Root X1", names)
        self.assertGreater(len(names), 100)

    def test_shipped_pem_matches_the_pinned_fingerprint(self):
        pem = resources.files("data_source.certs").joinpath(EXTRA_CA_FILES[0]).read_text()
        der = ssl.PEM_cert_to_DER_cert(pem)
        self.assertEqual(hashlib.sha256(der).hexdigest(), _ROOT_YR_CROSS_SHA256)

    def test_downloader_client_uses_the_verifying_context(self):
        with patch("data_source.core.downloader.httpx.Client") as client:
            Downloader(throttle_ms=0)
        ctx = client.call_args.kwargs["verify"]
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertIn("Root YR", {_subject(c).get("commonName") for c in ctx.get_ca_certs()})


if __name__ == "__main__":
    unittest.main()
