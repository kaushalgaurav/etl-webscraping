"""A site that forgets its middle certificate (meghealth.in) opens on Linux too.

Certificates are made here: a trusted root, a middle certificate it signed and
a site certificate the middle one signed. The test site sends only its own
certificate, and its CA Issuers link points at a plain-HTTP test server. The
check is plain OpenSSL, as truststore does on Linux.
"""
import datetime as dt
import http.server
import ipaddress
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

from app.modules.scraping import cert_chain, safety
from app.modules.scraping.fetcher import Fetcher


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(cn, key, issuer_cert=None, issuer_key=None, *, ca, aia=None, san=False):
    now = dt.datetime.now(dt.timezone.utc)
    builder = (x509.CertificateBuilder()
               .subject_name(_name(cn))
               .issuer_name(issuer_cert.subject if issuer_cert else _name(cn))
               .public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - dt.timedelta(days=1))
               .not_valid_after(now + dt.timedelta(days=30))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if ca:
        builder = builder.add_extension(
            x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                          content_commitment=False, key_encipherment=False,
                          data_encipherment=False, key_agreement=False,
                          encipher_only=False, decipher_only=False), critical=True)
    if aia:
        builder = builder.add_extension(x509.AuthorityInformationAccess([
            x509.AccessDescription(AuthorityInformationAccessOID.CA_ISSUERS,
                                   x509.UniformResourceIdentifier(aia))]), critical=False)
    if san:
        builder = builder.add_extension(x509.SubjectAlternativeName([
            x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False)
    return builder.sign(issuer_key or key, hashes.SHA256())


def _key():
    return ec.generate_private_key(ec.SECP256R1())


@pytest.fixture
def linux_check(monkeypatch, tmp_path):
    """Plain OpenSSL checker trusting only a test root (returned)."""
    cert_chain.forget_all()
    root_key = _key()
    root = _cert("Test Root", root_key, ca=True)
    roots = tmp_path / "roots.pem"
    roots.write_bytes(root.public_bytes(Encoding.PEM))
    monkeypatch.setattr(safety.truststore, "SSLContext", ssl.SSLContext)
    monkeypatch.setattr(safety.certifi, "where", lambda: str(roots))
    monkeypatch.setattr(cert_chain, "NEEDED", True)
    yield root, root_key
    cert_chain.forget_all()


@pytest.fixture
def tls_site(tmp_path):
    """Start an HTTPS site on localhost sending only `cert`; returns its URL."""
    servers = []

    def start(cert, key):
        pem = tmp_path / "site.pem"
        pem.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
                        + cert.public_bytes(Encoding.PEM))

        class Page(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "7")
                self.end_headers()
                self.wfile.write(b"data ok")

            def log_message(self, *_a):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(pem))  # own certificate only: no middle one
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"https://localhost:{server.server_address[1]}/page"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _der(cert):
    return cert.public_bytes(Encoding.DER)


def test_missing_middle_certificate_is_downloaded(linux_check, tls_site, httpserver, loopback_ok):
    root, root_key = linux_check
    mid_key, site_key = _key(), _key()
    middle = _cert("Test Middle", mid_key, root, root_key, ca=True)
    httpserver.expect_request("/middle.crt").respond_with_data(_der(middle))
    site = _cert("localhost", site_key, middle, mid_key, ca=False, san=True,
                 aia=httpserver.url_for("/middle.crt"))
    url = tls_site(site, site_key)

    assert Fetcher(policy=loopback_ok).get(url, max_bytes=1000).content == b"data ok"
    # Remembered: the next Search trusts it without downloading again.
    httpserver.clear_log()
    assert Fetcher(policy=loopback_ok).get(url, max_bytes=1000).content == b"data ok"
    assert not httpserver.log


def test_without_filling_in_it_is_a_certificate_error(linux_check, tls_site, httpserver,
                                                      loopback_ok, monkeypatch):
    root, root_key = linux_check
    mid_key, site_key = _key(), _key()
    middle = _cert("Test Middle", mid_key, root, root_key, ca=True)
    httpserver.expect_request("/middle.crt").respond_with_data(_der(middle))
    site = _cert("localhost", site_key, middle, mid_key, ca=False, san=True,
                 aia=httpserver.url_for("/middle.crt"))
    url = tls_site(site, site_key)
    monkeypatch.setattr(cert_chain, "NEEDED", False)  # macOS/Windows: the OS does it

    with pytest.raises(safety.ScrapeBlocked) as e:
        Fetcher(policy=loopback_ok).get(url, max_bytes=1000)
    assert e.value.code == "certificate_error"


def test_chain_must_still_end_at_a_trusted_root(linux_check, tls_site, httpserver, loopback_ok):
    """A downloaded root is never trusted: a chain up to an unknown root fails."""
    other_key, mid_key, site_key = _key(), _key(), _key()
    other_root = _cert("Unknown Root", other_key, ca=True)
    middle = _cert("Test Middle", mid_key, other_root, other_key, ca=True,
                   aia=httpserver.url_for("/root.crt"))
    httpserver.expect_request("/middle.crt").respond_with_data(_der(middle))
    httpserver.expect_request("/root.crt").respond_with_data(_der(other_root))
    site = _cert("localhost", site_key, middle, mid_key, ca=False, san=True,
                 aia=httpserver.url_for("/middle.crt"))
    url = tls_site(site, site_key)

    with pytest.raises(safety.ScrapeBlocked) as e:
        Fetcher(policy=loopback_ok).get(url, max_bytes=1000)
    assert e.value.code == "certificate_error"
    assert cert_chain.learned_pem().count("BEGIN CERTIFICATE") == 1  # the middle, not the root


def test_a_certificate_that_did_not_sign_the_site_is_ignored(linux_check, tls_site,
                                                            httpserver, loopback_ok):
    root, root_key = linux_check
    mid_key, site_key, stranger_key = _key(), _key(), _key()
    middle = _cert("Test Middle", mid_key, root, root_key, ca=True)
    stranger = _cert("Test Middle", stranger_key, root, root_key, ca=True)  # same name, other key
    httpserver.expect_request("/middle.crt").respond_with_data(_der(stranger))
    site = _cert("localhost", site_key, middle, mid_key, ca=False, san=True,
                 aia=httpserver.url_for("/middle.crt"))
    url = tls_site(site, site_key)

    with pytest.raises(safety.ScrapeBlocked) as e:
        Fetcher(policy=loopback_ok).get(url, max_bytes=1000)
    assert e.value.code == "certificate_error"
    assert cert_chain.learned_pem() == ""


def test_only_a_missing_link_is_worth_a_download():
    assert cert_chain.missing_issuer(Exception(
        "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local "
        "issuer certificate (_ssl.c:1007)"))
    assert not cert_chain.missing_issuer(Exception("certificate has expired"))
    assert not cert_chain.missing_issuer(Exception("Hostname mismatch"))


def test_reads_pem_and_pkcs7_downloads():
    key = _key()
    cert = _cert("Test Root", key, ca=True)
    assert cert_chain.read_certificates(_der(cert)) == [cert]
    assert cert_chain.read_certificates(cert.public_bytes(Encoding.PEM)) == [cert]
    from cryptography.hazmat.primitives.serialization import pkcs7
    bundle = pkcs7.serialize_certificates([cert], Encoding.DER)
    assert cert_chain.read_certificates(bundle) == [cert]
    assert cert_chain.read_certificates(b"<html>not a certificate</html>") == []
