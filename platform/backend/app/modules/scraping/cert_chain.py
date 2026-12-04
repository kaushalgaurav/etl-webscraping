"""Fill in a middle certificate a site forgot to send, as browsers do.

A site's certificate is signed by a middle ("intermediate") certificate, which
is signed by a root the computer trusts. The site is meant to send the middle
one too. Some don't, or send the wrong one (meghealth.in sends a Sectigo chain
for a RapidSSL certificate). Browsers, macOS and Windows then download the
missing one from the address written inside the site's certificate (its
"CA Issuers" link). OpenSSL, which truststore uses on Linux, never does, so
the same site opens on a Mac and fails on the Linux server.

This module does that download. Nothing gets trusted more than before:
- only middle certificates are added (CA, not self-signed); a downloaded root
  is never added, so every chain must still end at a root the server trusts;
- a downloaded certificate is kept only if it really signed the one below it;
- partial chains stay off (safety.py), so a middle certificate is never
  treated as an end point on its own.
The certificates learned are remembered for the life of the process, so the
next Search of that site doesn't download them again.
"""
import socket
import ssl
import sys
import threading
from collections.abc import Callable

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID

from app.modules.scraping.safety import AddressPolicy, resolve_checked

# The OS checker downloads missing middle certificates itself on macOS and
# Windows; only OpenSSL (Linux) needs this. Off there also because truststore
# treats added certificates as trust anchors on macOS.
NEEDED = sys.platform not in ("darwin", "win32")

MAX_DEPTH = 3            # middle certificates followed above the site's own
MAX_CERT_BYTES = 65536   # a certificate (or a small bundle) is a few KB
MAX_LEARNED = 200        # remembered for the process; plenty for real sites

# OpenSSL's words for "the chain is missing a link". Other faults (expired,
# wrong name, self-signed) can't be fixed by a download, so none is tried.
_MISSING_ISSUER = ("unable to get local issuer certificate",
                   "unable to verify the first certificate",
                   "unable to get issuer certificate")

_lock = threading.Lock()
_learned: dict[bytes, str] = {}  # SHA-256 fingerprint -> PEM


def missing_issuer(exc: BaseException) -> bool:
    """True when a certificate error says a middle certificate is missing."""
    text = str(exc).lower()
    return any(words in text for words in _MISSING_ISSUER)


def learned_pem() -> str:
    """Every middle certificate learned so far, as one PEM text ("" if none)."""
    with _lock:
        return "".join(_learned.values())


def forget_all() -> None:
    """Tests only."""
    with _lock:
        _learned.clear()


def server_certificate(host: str, port: int, policy: AddressPolicy,
                       timeout: float) -> x509.Certificate:
    """The site's own certificate, read without checking it (only to find its
    CA Issuers link). Same address guard as every other connection."""
    address = resolve_checked(host, port, policy)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((address, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise ssl.SSLError("the site sent no certificate")
    return x509.load_der_x509_certificate(der)


def issuer_links(cert: x509.Certificate) -> list[str]:
    try:
        aia = cert.extensions.get_extension_for_oid(
            ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
    except x509.ExtensionNotFound:
        return []
    return [d.access_location.value for d in aia
            if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS
            and isinstance(d.access_location, x509.UniformResourceIdentifier)
            and d.access_location.value.lower().startswith(("http://", "https://"))]


def read_certificates(data: bytes) -> list[x509.Certificate]:
    """A CA Issuers download: one DER or PEM certificate, or a PKCS#7 bundle."""
    readers = (lambda d: [x509.load_der_x509_certificate(d)],
               x509.load_pem_x509_certificates,
               pkcs7.load_der_pkcs7_certificates,
               pkcs7.load_pem_pkcs7_certificates)
    for read in readers:
        try:
            found = read(data)
        except (ValueError, TypeError):
            continue
        if found:
            return list(found)
    return []


def _self_signed(cert: x509.Certificate) -> bool:
    return cert.subject == cert.issuer


def _is_ca(cert: x509.Certificate) -> bool:
    try:
        return bool(cert.extensions.get_extension_for_oid(
            ExtensionOID.BASIC_CONSTRAINTS).value.ca)
    except x509.ExtensionNotFound:
        return False


def _signed(child: x509.Certificate, issuer: x509.Certificate) -> bool:
    try:
        child.verify_directly_issued_by(issuer)
        return True
    except Exception:  # wrong name, wrong key, unsupported algorithm
        return False


def _issuer_of(cert: x509.Certificate,
               download: Callable[[str], bytes]) -> x509.Certificate | None:
    for link in issuer_links(cert):
        try:
            data = download(link)
        except Exception:  # unreachable link: try the next one
            continue
        for candidate in read_certificates(data[:MAX_CERT_BYTES]):
            if _is_ca(candidate) and _signed(cert, candidate):
                return candidate
    return None


def fill_missing(cert: x509.Certificate, download: Callable[[str], bytes]) -> list[str]:
    """Follow CA Issuers links up from `cert`; return the PEM of each middle
    certificate found (also remembered for later sessions). A root found on
    the way ends the walk and is not added (the server's own roots decide)."""
    found = []
    for _ in range(MAX_DEPTH):
        if _self_signed(cert):
            break
        issuer = _issuer_of(cert, download)
        if issuer is None or _self_signed(issuer):
            break
        pem = issuer.public_bytes(Encoding.PEM).decode("ascii")
        key = issuer.fingerprint(hashes.SHA256())
        with _lock:
            if key not in _learned and len(_learned) < MAX_LEARNED:
                _learned[key] = pem
        found.append(pem)
        cert = issuer
    return found
