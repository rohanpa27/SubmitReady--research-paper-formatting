"""Download a guidelines page without letting users reach internal addresses."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from lxml import html

MAX_BYTES = 3 * 1024 * 1024


class FetchError(ValueError):
    pass


def check_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username:
        raise FetchError("Enter a full web address starting with https://")
    if parsed.port not in (None, 80, 443):
        raise FetchError("That address uses an unusual port.")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except OSError as exc:
        raise FetchError("We could not find that website.") from exc
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise FetchError("That address is not a public website.")
    return url


def html_to_text(content: bytes) -> str:
    tree = html.fromstring(content)
    for node in tree.xpath("//script|//style|//nav|//header|//footer|//noscript"):
        node.drop_tree()
    for node in tree.xpath("//p|//li|//h1|//h2|//h3|//h4|//tr|//br|//div"):
        node.tail = "\n" + (node.tail or "")
    lines = (" ".join(line.split()) for line in tree.text_content().splitlines())
    return "\n".join(line for line in lines if line)


def fetch_text(url: str) -> str:
    with httpx.Client(timeout=20, trust_env=False, follow_redirects=False,
                      headers={"User-Agent": "SubmitReady-guideline-reader/1.0"}) as client:
        for _ in range(5):
            check_url(url)
            try:
                with client.stream("GET", url) as response:
                    stream = response.extensions.get("network_stream")
                    peer = stream.get_extra_info("server_addr") if stream else None
                    if peer and not ipaddress.ip_address(peer[0].split("%")[0]).is_global:
                        raise FetchError("That address is not a public website.")
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code != 200:
                        raise FetchError(f"The website refused the request ({response.status_code}). Paste the guidelines text instead.")
                    if "html" not in response.headers.get("content-type", "html") and "text" not in response.headers.get("content-type", ""):
                        raise FetchError("That link is not a web page. Paste the guidelines text instead.")
                    body = b""
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise FetchError("That page is too large. Paste the relevant section instead.")
            except httpx.HTTPError as exc:
                raise FetchError("We could not load that page. Paste the guidelines text instead.") from exc
            text = html_to_text(body) if body.strip() else ""
            if len(text) < 300:
                raise FetchError("That page had almost no readable text. Paste the guidelines text instead.")
            return text
    raise FetchError("Too many redirects.")
