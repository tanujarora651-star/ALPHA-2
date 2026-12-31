"""Certificate checks that also trust the computer's own store. Antivirus web shields
(Avast and others) and company proxies re-sign HTTPS with a certificate that only the
operating system knows about. Checks are never turned off."""
import ssl
import certifi


def context() -> ssl.SSLContext:
    c = ssl.create_default_context()
    c.load_verify_locations(certifi.where())
    return c
