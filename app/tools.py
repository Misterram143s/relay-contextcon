"""The tool layer: allowlists, SSRF guards, byte caps, retries, idempotency."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx

USER_AGENT = "Relay/1.0 (+autonomous research agent)"
LINK_RE = re.compile(r"href=[\"']([^\"'#]+)[\"']", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")


class ToolError(RuntimeError):
    """A tool refused or failed in a way the agent should see."""


@dataclass
class ToolResult:
    tool: str
    args: dict
    ok: bool
    data: dict = field(default_factory=dict)
    error: str | None = None
    latency_ms: int = 0


@dataclass
class Tool:
    name: str
    description: str
    risky: bool = False


TOOLS: dict[str, Tool] = {
    "http_get": Tool("http_get", "Fetch one public http(s) URL and return readable text. args: {url}"),
    "extract_links": Tool("extract_links", "List the links inside a page you already fetched. args: {text, base_url}"),
    "store_record": Tool("store_record", "Write a finding to durable memory, deduplicated by content. args: {title, note, source_url}"),
    "recall": Tool("recall", "Search durable memory from earlier runs. args: {query}"),
    "publish_brief": Tool(
        "publish_brief",
        "Publish the finished brief to an external destination. Requires a human approval. args: {brief}",
        risky=True,
    ),
}


def _is_public_host(host: str) -> bool:
    """Reject loopback, private, link-local and otherwise internal addresses."""
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
            or addr.is_unspecified
        ):
            return False
    return True


def _domain_allowed(url: str, allowed: tuple[str, ...]) -> bool:
    if not allowed:
        return True
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in allowed)


def fetch_text(url: str, *, timeout: float, max_bytes: int, allowed: tuple[str, ...]) -> dict:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ToolError(f"scheme not allowed: {parsed.scheme or 'none'}")
    if not parsed.hostname:
        raise ToolError("url has no host")
    if not _domain_allowed(url, allowed):
        raise ToolError(f"domain not on the allowlist: {parsed.hostname}")
    if not _is_public_host(parsed.hostname):
        raise ToolError(f"host resolves to a non-public address: {parsed.hostname}")
    last: Exception | None = None
    for attempt in range(1, 4):
        try:
            with httpx.Client(
                timeout=timeout,
                follow_redirects=True,
                headers={"user-agent": USER_AGENT},
                max_redirects=3,
            ) as client:
                with client.stream("GET", url) as resp:
                    if resp.status_code >= 400:
                        raise ToolError(f"upstream {resp.status_code}")
                    chunks: list[bytes] = []
                    size = 0
                    for chunk in resp.iter_bytes():
                        size += len(chunk)
                        chunks.append(chunk)
                        if size >= max_bytes:
                            break
                    raw = b"".join(chunks)[:max_bytes]
                    ctype = resp.headers.get("content-type", "")
                    return {
                        "status": resp.status_code,
                        "content_type": ctype,
                        "bytes": size,
                        "truncated": size >= max_bytes,
                        "text": readable(raw, ctype),
                        "final_url": str(resp.url),
                    }
        except (ToolError, httpx.HTTPError) as exc:
            last = exc
            if attempt == 3:
                break
            time.sleep(0.4 * attempt)
    raise ToolError(f"fetch failed: {last}")


def readable(raw: bytes, content_type: str) -> str:
    text = raw.decode("utf-8", errors="replace")
    if "html" in content_type or text.lstrip().startswith("<"):
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
        text = TAG_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def extract_links(text: str, base_url: str = "") -> list[str]:
    found = []
    for match in LINK_RE.findall(text or ""):
        absolute = urljoin(base_url, match) if base_url else match
        if absolute.startswith(("http://", "https://")) and absolute not in found:
            found.append(absolute)
    return found[:40]


def content_hash(title: str, note: str, source_url: str | None) -> str:
    blob = "|".join([title.strip().lower(), note.strip().lower(), (source_url or "").strip().lower()])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
