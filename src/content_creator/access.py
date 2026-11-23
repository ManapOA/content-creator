import base64
import binascii
import secrets
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def studio_access(request: Request, password: str) -> JSONResponse | None:
    if not password and request.url.hostname not in LOOPBACK:
        return JSONResponse({"detail": "Local studio accepts only loopback hostnames"}, status_code=403)

    if password and not authenticated(request.headers.get("authorization", ""), password):
        return JSONResponse(
            {"detail": "Studio sign-in required"}, status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Content Creator", charset="UTF-8"'},
        )

    if request.method in READ_METHODS:
        return None
    if request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"detail": "Cross-site studio action blocked"}, status_code=403)
    origin = request.headers.get("origin")
    if origin:
        try:
            source = urlsplit(origin)
            same_origin = (source.scheme == request.url.scheme
                           and source.netloc.lower() == request.url.netloc.lower()
                           and source.path == "" and not source.query and not source.fragment)
        except ValueError:
            same_origin = False
        if not same_origin:
            return JSONResponse({"detail": "Cross-origin studio action blocked"}, status_code=403)
    return None


def authenticated(header: str, password: str) -> bool:
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        credential = base64.b64decode(token, validate=True)
    except (binascii.Error, ValueError):
        return False
    expected = b"operator:" + password.encode("utf-8")
    return secrets.compare_digest(credential, expected)

