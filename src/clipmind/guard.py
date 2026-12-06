"""Refuse requests that a web page on another site could make through the user's browser.

clipmind has no login: it trusts whoever can reach it. Two browser tricks would let any website the user visits
reach it anyway:
 - a page sends a form or fetch() to http://127.0.0.1:8765/api/... (cross-site request): the browser marks it with
   an Origin (or Sec-Fetch-Site) header from the other site, so writes from another origin are refused;
 - a page's own hostname is made to point at 127.0.0.1 (DNS rebinding): the Host header then names that site, so
   only this computer's names are accepted as Host, unless the user opened clipmind to the network on purpose.
Scripts and the CLI (curl, start.sh, stop.sh) send neither header and are not affected.
"""
from __future__ import annotations

from urllib.parse import urlsplit

LOOPBACK = {"localhost", "127.0.0.1", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _hostname(netloc: str) -> str:
    """'127.0.0.1:8765' -> '127.0.0.1', '[::1]:8765' -> '::1', 'Example.COM' -> 'example.com'."""
    try:
        return (urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


def host_ok(host_header: str, listen_host: str, extra: str, in_docker: bool) -> bool:
    """Is the Host header one this app answers to?"""
    names = {n.strip().lower() for n in extra.split(",") if n.strip()}
    if "*" in names:
        return True
    # listening on the network on purpose (not Docker, whose port is published on 127.0.0.1 only): any name
    if not in_docker and _hostname(listen_host) not in LOOPBACK | {""}:
        return True
    name = _hostname(host_header)
    return name in LOOPBACK or name in names


def refusal(method: str, host_header: str, origin: str | None, fetch_site: str | None, listen_host: str,
            extra: str, in_docker: bool) -> str | None:
    """Why this request is refused, or None to let it through."""
    if not host_ok(host_header, listen_host, extra, in_docker):
        return f"unknown host {host_header!r}: add it under Settings → App → Other addresses"
    if method.upper() in SAFE_METHODS:
        return None
    if origin is not None:
        # a write from a page: it must be one of clipmind's own pages (same host and port)
        if origin == "null" or urlsplit(origin).netloc.lower() != host_header.lower():
            return "request from another website"
    elif fetch_site == "cross-site":
        return "request from another website"
    return None
