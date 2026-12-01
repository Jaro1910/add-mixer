"""Reading a web page given by the user: text, product data, picture addresses (SPEC 3: a core function).

Standard library parser only. Structured product data (schema.org JSON-LD, Open Graph) is preferred
because shops publish name, price and pictures there in a form that needs no guessing.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from .errors import AppError

MAX_BYTES = 5 * 2**20
SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "nav", "footer", "form", "header", "aside"}
BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "section", "article", "td", "th", "dt", "dd"}
VOID = {"br", "img", "meta", "link", "input", "hr", "source", "area", "base", "col", "embed", "track", "wbr"}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; add-mixer)", "Accept": "text/html,application/xhtml+xml",
           "Accept-Language": "*"}


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.meta, self.ld, self.images, self.parts = "", {}, [], [], []
        self._skip, self._in_title, self._in_ld = 0, False, False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self._in_ld, self._buf = True, []
        if tag in SKIP and tag not in VOID:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"].strip())
        elif tag == "img" and not self._skip:
            src = a.get("src") or a.get("data-src") or ""
            if src and not src.startswith("data:"):
                self.images.append(src)
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self._in_ld = False
            try:
                self.ld.append(json.loads("".join(self._buf)))
            except ValueError:
                pass
        if tag in SKIP and tag not in VOID and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_ld:
            self._buf.append(data)
        elif self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def _products(node: Any) -> list[dict]:
    """Every schema.org Product in a JSON-LD value, however it is nested."""
    found = []
    if isinstance(node, list):
        for x in node:
            found += _products(x)
    elif isinstance(node, dict):
        kind = node.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "Product" in kinds:
            found.append(node)
        for key in ("@graph", "mainEntity", "itemListElement", "item"):
            if key in node:
                found += _products(node[key])
    return found


def _text(value: Any) -> str:
    if isinstance(value, dict):
        return _text(value.get("name") or value.get("@value") or "")
    if isinstance(value, list):
        return ", ".join(t for t in (_text(v) for v in value) if t)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(value or ""))).strip()


def parse(html: str, url: str) -> dict:
    page = _Page()
    page.feed(html)
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in "".join(page.parts).split("\n")]
    text, seen = [], set()
    for line in lines:  # menus and repeated blocks appear many times; keep the first occurrence
        if len(line) > 1 and line not in seen:
            seen.add(line)
            text.append(line)
    product: dict[str, str] = {}
    images: list[str] = []
    for p in _products(page.ld):
        offers = p.get("offers")
        offer = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
        price = _text(offer.get("price") or offer.get("lowPrice") or "")
        fields = {"name": _text(p.get("name")), "description": _text(p.get("description")),
                  "brand": _text(p.get("brand")), "sku": _text(p.get("sku")),
                  "price": f"{price} {_text(offer.get('priceCurrency'))}".strip() if price else "",
                  "availability": _text(offer.get("availability")).rsplit("/", 1)[-1]}
        for k, v in fields.items():
            if v and k not in product:
                product[k] = v
        img = p.get("image")
        for x in img if isinstance(img, list) else [img]:
            x = x.get("url") if isinstance(x, dict) else x
            if isinstance(x, str) and x:
                images.append(x)
    m = page.meta
    if not product.get("price") and (m.get("product:price:amount") or m.get("og:price:amount")):
        product["price"] = f"{m.get('product:price:amount') or m.get('og:price:amount')} " \
                           f"{m.get('product:price:currency') or m.get('og:price:currency') or ''}".strip()
    if m.get("og:image"):
        images.append(m["og:image"])
    images += page.images
    out_images, seen_img = [], set()
    for src in images:
        full = urljoin(url, src)
        if urlparse(full).scheme in ("http", "https") and full not in seen_img:
            seen_img.add(full)
            out_images.append(full)
    return {"url": url, "title": re.sub(r"\s+", " ", page.title).strip() or m.get("og:title", ""),
            "description": m.get("og:description") or m.get("description") or "",
            "product": product, "text": "\n".join(text), "images": out_images,
            "structured_images": len([1 for p in _products(page.ld) if p.get("image")]) + (1 if m.get("og:image") else 0)}


def _check(url: str) -> str:
    url = url.strip()
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
        raise AppError("url_invalid", url, url=url)
    return url


async def fetch(url: str) -> dict:
    url = _check(url)
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30, headers=HEADERS) as client:
            async with client.stream("GET", url) as r:
                r.raise_for_status()
                kind = r.headers.get("content-type", "")
                if "html" not in kind and "xml" not in kind and "text" not in kind:
                    raise AppError("url_not_a_page", f"{url}: {kind}", url=url)
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                encoding = r.encoding or "utf-8"
                final = str(r.url)
    except httpx.HTTPStatusError as e:
        raise AppError("url_failed", f"{url}: HTTP {e.response.status_code}", url=url) from e
    except httpx.HTTPError as e:
        raise AppError("url_failed", f"{url}: {type(e).__name__} {e}", url=url) from e
    return parse(body.decode(encoding, errors="replace"), final)


async def download_image(url: str, dest_without_suffix, max_bytes: int = 15 * 2**20):
    """Save a picture from a page. Returns the path, or None when the address is not a usable picture."""
    kinds = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30, headers={**HEADERS, "Accept": "image/*"}) as c:
            r = await c.get(_check(url))
            r.raise_for_status()
    except (httpx.HTTPError, AppError):
        return None
    suffix = kinds.get(r.headers.get("content-type", "").split(";")[0].strip().lower())
    if not suffix or not 2000 < len(r.content) <= max_bytes:  # tiny files are icons and tracking pixels
        return None
    dest = dest_without_suffix.with_name(dest_without_suffix.name + suffix)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(r.content)
    return dest
