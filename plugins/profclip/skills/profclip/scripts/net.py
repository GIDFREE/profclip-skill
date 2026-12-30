"""Downloads that also work on a university network that inspects encrypted connections.

Such a network (Tel Aviv University's does) answers with its own certificate, issued by the university. Windows trusts
it, but Python 3.13 and later refuse it by default (VERIFY_X509_STRICT: "Missing Authority Key Identifier"). Here the
computer's own certificate store is used when the truststore package is there, and only that one strict check is
switched off; the chain of certificates is still checked."""
import ssl, urllib.request

_CTX = None


def context():
    global _CTX
    if _CTX is None:
        try:
            import truststore; _CTX = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:
            _CTX = ssl.create_default_context()
        try: _CTX.verify_flags &= ~getattr(ssl, 'VERIFY_X509_STRICT', 0)
        except Exception: pass
    return _CTX


def urlopen(req, timeout=60):
    return urllib.request.urlopen(req, timeout=timeout, context=context())
