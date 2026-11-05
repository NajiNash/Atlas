"""Fetch public HTML with pinned destinations and libcurl transfer deadlines."""

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import certifi
import dns.exception
import dns.resolver
import pycurl

from atlas_api.config import Settings
from atlas_api.ingestion_errors import IngestionError

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
REDIRECTS = {301, 302, 303, 307, 308}
GLOBAL_IPV6 = ipaddress.ip_network("2000::/3")
AZURE_PLATFORM = ipaddress.ip_address("168.63.129.16")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


@dataclass(frozen=True)
class Destination:
    url: str
    host: str
    port: int
    literal: Address | None


@dataclass(frozen=True)
class Transfer:
    status: int
    headers: dict[str, str]
    body: bytes


def blocked() -> IngestionError:
    return IngestionError("unsafe_destination", "Only public webpage destinations are allowed.")


def public_address(value: str) -> Address:
    address = ipaddress.ip_address(value)
    if (
        address == AZURE_PLATFORM
        or not address.is_global
        or address.is_multicast
        or address.is_reserved
    ):
        raise blocked()
    if isinstance(address, ipaddress.IPv6Address) and (
        address not in GLOBAL_IPV6 or address.ipv4_mapped or address.sixtofour or address.teredo
    ):
        raise blocked()
    return address


def parse_url(raw: str) -> Destination:
    try:
        if len(raw) > 2048 or any(c.isspace() or ord(c) < 32 or c == "\\" for c in raw):
            raise ValueError
        parts = urlsplit(raw)
        if parts.scheme not in {"http", "https"} or not parts.hostname or "@" in parts.netloc:
            raise ValueError
        port = 443 if parts.scheme == "https" else 80
        if parts.port is not None and parts.port != port:
            raise ValueError
        host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None:
            literal = public_address(host)
            authority = f"[{literal}]" if literal.version == 6 else str(literal)
        else:
            labels = host.split(".")
            # A DNS-style terminal label rules out alternate numeric IPv4 forms.
            if (
                len(host) > 253
                or len(labels) < 2
                or not labels[-1][0:1].isalpha()
                or not all(LABEL.fullmatch(label) for label in labels)
                or labels[-1] in {"localhost", "local", "internal", "onion", "test", "invalid"}
            ):
                raise ValueError
            authority = host
        url = urlunsplit(
            (
                parts.scheme,
                authority,
                quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~"),
                quote(parts.query, safe="/?%:@!$&'()*+,;=-._~"),
                "",
            )
        )
        if len(url) > 2048:
            raise ValueError
        return Destination(url, host, port, literal)
    except (ValueError, UnicodeError) as exc:
        raise IngestionError("invalid_url", "Enter a public HTTP or HTTPS webpage URL.") from exc


def remaining(deadline: float) -> float:
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise IngestionError(
            "fetch_timeout", "The webpage took too long to respond.", transient=True
        )
    return seconds


def resolve_public(destination: Destination, deadline: float) -> list[Address]:
    if destination.literal is not None:
        return [destination.literal]
    resolver = dns.resolver.Resolver()
    addresses: list[Address] = []
    try:
        for family in ("A", "AAAA"):
            try:
                result = resolver.resolve(
                    destination.host + ".",
                    family,
                    lifetime=min(4, remaining(deadline)),
                    search=False,
                )
                addresses.extend(public_address(str(record)) for record in result)
            except dns.resolver.NoAnswer:
                continue
    except dns.exception.Timeout as exc:
        raise IngestionError(
            "fetch_timeout", "The webpage address lookup timed out.", transient=True
        ) from exc
    except dns.exception.DNSException as exc:
        raise IngestionError("dns_failed", "The webpage address could not be resolved.") from exc
    if not addresses:
        raise IngestionError("dns_failed", "The webpage address could not be resolved.")
    return addresses


def transfer(
    destination: Destination, addresses: list[Address], maximum: int, deadline: float
) -> Transfer:
    approved = frozenset(addresses)
    body = bytearray()
    headers: dict[str, str] = {}
    header_bytes = 0
    exceeded = False

    def write(data: bytes) -> int:
        nonlocal exceeded
        if len(body) + len(data) > maximum:
            exceeded = True
            return 0
        body.extend(data)
        return len(data)

    def header(data: bytes) -> int:
        nonlocal header_bytes, exceeded
        header_bytes += len(data)
        if header_bytes > 65536:
            exceeded = True
            return 0
        if data.startswith(b"HTTP/"):
            headers.clear()
        elif b":" in data:
            name, value = data.decode("latin-1").split(":", 1)
            key = name.lower()
            # Reject ambiguous security-relevant duplicate headers at classification.
            headers[key] = headers[key] + "," + value.strip() if key in headers else value.strip()
        return len(data)

    def open_socket(_purpose: int, address: tuple) -> socket.socket | int:
        family, kind, protocol, peer = address
        if ipaddress.ip_address(peer[0]) not in approved or peer[1] != destination.port:
            return pycurl.SOCKET_BAD
        return socket.socket(family, kind, protocol)

    with pycurl.Curl() as curl:
        curl.setopt(pycurl.URL, destination.url)
        curl.setopt(pycurl.PROTOCOLS, pycurl.PROTO_HTTP | pycurl.PROTO_HTTPS)
        curl.setopt(pycurl.FOLLOWLOCATION, 0)
        curl.setopt(pycurl.PROXY, "")
        curl.setopt(pycurl.NETRC, pycurl.NETRC_IGNORED)
        curl.setopt(pycurl.NOSIGNAL, 1)
        curl.setopt(pycurl.SSL_VERIFYPEER, 1)
        curl.setopt(pycurl.SSL_VERIFYHOST, 2)
        curl.setopt(pycurl.CAINFO, certifi.where())
        curl.setopt(pycurl.HTTP_CONTENT_DECODING, 0)
        curl.setopt(pycurl.HTTPHEADER, ["Accept-Encoding: identity", "Accept: text/html"])
        curl.setopt(pycurl.USERAGENT, "Atlas/0.3 source ingestion")
        milliseconds = max(1, int(remaining(deadline) * 1000))
        curl.setopt(pycurl.TIMEOUT_MS, milliseconds)
        curl.setopt(pycurl.CONNECTTIMEOUT_MS, min(5000, milliseconds))
        curl.setopt(pycurl.LOW_SPEED_LIMIT, 32)
        curl.setopt(pycurl.LOW_SPEED_TIME, 6)
        curl.setopt(pycurl.MAXFILESIZE_LARGE, maximum)
        curl.setopt(pycurl.WRITEFUNCTION, write)
        curl.setopt(pycurl.HEADERFUNCTION, header)
        curl.setopt(pycurl.OPENSOCKETFUNCTION, open_socket)
        if destination.literal is None:
            peers = ",".join(f"[{ip}]" if ip.version == 6 else str(ip) for ip in addresses)
            curl.setopt(pycurl.RESOLVE, [f"{destination.host}:{destination.port}:{peers}"])
        try:
            curl.perform()
        except pycurl.error as exc:
            code = exc.args[0]
            if exceeded or code == pycurl.E_FILESIZE_EXCEEDED:
                raise IngestionError(
                    "html_limit", "The webpage response exceeds size limits."
                ) from exc
            if code == pycurl.E_OPERATION_TIMEDOUT:
                raise IngestionError(
                    "fetch_timeout", "The webpage took too long to respond.", transient=True
                ) from exc
            raise IngestionError(
                "fetch_failed",
                "The webpage could not be fetched securely.",
                transient=code in {pycurl.E_COULDNT_CONNECT, pycurl.E_RECV_ERROR},
            ) from exc
        if ipaddress.ip_address(curl.getinfo(pycurl.PRIMARY_IP)) not in approved:
            raise blocked()
        return Transfer(curl.getinfo(pycurl.RESPONSE_CODE), headers, bytes(body))


def fetch_html(
    url: str,
    settings: Settings,
    *,
    resolve: Callable[[Destination, float], list[Address]] = resolve_public,
    request: Callable[[Destination, list[Address], int, float], Transfer] = transfer,
) -> tuple[bytes, str, str]:
    deadline = monotonic() + settings.url_timeout_seconds
    for hop in range(settings.url_max_redirects + 1):
        destination = parse_url(url)
        addresses = [public_address(str(ip)) for ip in resolve(destination, deadline)]
        if not addresses:
            raise blocked()
        response = request(destination, addresses, settings.html_max_bytes, deadline)
        remaining(deadline)
        if response.status in REDIRECTS:
            location = response.headers.get("location")
            if not location or hop == settings.url_max_redirects:
                raise IngestionError(
                    "redirect_limit", "The webpage has an unsupported redirect chain."
                )
            url = urljoin(destination.url, location)
            continue
        if response.status != 200:
            raise IngestionError(
                "page_unavailable",
                "The webpage did not return a readable page.",
                transient=response.status == 429 or response.status >= 500,
            )
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise IngestionError(
                "encoding_unsupported", "The webpage uses unsupported compression."
            )
        media = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if media not in {"text/html", "application/xhtml+xml"}:
            raise IngestionError("type_unsupported", "The URL must return an HTML webpage.")
        return response.body, destination.url, media
    raise AssertionError("Redirect budget exhausted")
