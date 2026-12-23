"""Native Embase API client (Elsevier DaaS XML response, October 2023 schema)."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date
from typing import Self
from xml.etree import ElementTree as ET

import httpx

from litreview.models import ArticleMetadata, DatabaseSource

logger = logging.getLogger(__name__)


class EmbaseError(RuntimeError):
    """Sanitized error; never includes credentials, request URLs or response bodies."""


def _query(query: str, date_from: int | None, date_to: int | None) -> str:
    # The shared pipeline generates double-quoted terms. Embase uses single quotes.
    query = re.sub(r'"([^"]*)"', lambda m: "'" + m[1].replace("'", "''") + "'", query.strip())
    if not query:
        raise ValueError("Embase query must not be empty")
    if date_from is not None or date_to is not None:
        first = date_from if date_from is not None else 1900
        last = date_to if date_to is not None else max(date.today().year, first)
        if first > last:
            raise ValueError("Invalid Embase publication year range")
        query = f"({query}) AND [{first}-{last}]/py"
    return query


def _text(node: ET.Element | None) -> str:
    return "".join(node.itertext()).strip() if node is not None else ""


def _parse_page(content: bytes) -> list[ET.Element]:
    # Reject DTD/entity declarations; no external entities or untrusted expansion.
    if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
        raise EmbaseError("Unexpected XML declaration in Embase response")
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        raise EmbaseError("Embase returned invalid XML") from None
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    dataset = root if root.tag == "bibdataset" else root.find(".//bibdataset")
    if dataset is None:
        raise EmbaseError("Embase response lacks a bibdataset; check entitlement and response format")
    records = dataset.findall("./item/bibrecord")
    if not records and (dataset.find("item") is not None or dataset.find("bibrecord") is not None):
        raise EmbaseError("Unexpected Embase record schema")
    return records


def _article(record: ET.Element) -> ArticleMetadata:
    title = _text(record.find("./head/citation-title/titletext"))
    if not title:
        raise EmbaseError("Embase record is missing its title")
    authors = []
    author_nodes = record.findall("./head/author-group/author")
    def author_order(a: ET.Element) -> int:
        seq = a.get("seq", "")
        return int(seq) if seq.isdigit() else 999999

    for author in sorted(author_nodes, key=author_order):
        surname = _text(author.find("surname"))
        given = _text(author.find("given-name")) or _text(author.find("initials"))
        name = f"{surname}, {given}" if surname and given else surname or _text(author.find("indexed-name"))
        if name and name not in authors:
            authors.append(name)
    abstracts = record.findall("./head/abstracts/abstract")
    abstract = next((a for a in abstracts if a.get("{http://www.w3.org/XML/1998/namespace}lang") == "en"), None)
    if abstract is None and abstracts:
        abstract = abstracts[0]
    source = record.find("./head/source")
    if source is None:
        source = ET.Element("source")
    pubyear = source.find("publicationyear")
    year = (pubyear.get("first") if pubyear is not None else None) or _text(source.find("./publicationdate/year"))
    voliss = source.find("./volisspag/voliss")
    return ArticleMetadata(
        title=title,
        authors=authors,
        abstract="\n".join(_text(p) for p in abstract.findall(".//para")) if abstract is not None else "",
        doi=_text(record.find("./item-info/itemidlist/doi")) or None,
        pmid=_text(record.find("./item-info/itemidlist/itemid[@idtype='MEDL']")) or None,
        year=int(year) if year and year.isdigit() else None,
        journal=_text(source.find("sourcetitle")),
        issn=_text(source.find("issn")) or None,
        volume=voliss.get("volume") if voliss is not None else None,
        issue=voliss.get("issue") if voliss is not None else None,
        pages=_text(source.find("article-number")) or None,
        source_db=DatabaseSource.EMBASE,
    )


class EmbaseClient:
    """Native Embase search; never substitutes Scopus results."""

    BASE_URL = "https://api.elsevier.com"
    ENDPOINT = "/content/embase/article"

    def __init__(self, api_key: str, inst_token: str = "", *, transport: httpx.AsyncBaseTransport | None = None):
        if not api_key.strip():
            raise EmbaseError("EMBASE_API_KEY is missing")
        headers = {"X-ELS-APIKey": api_key, "Accept": "application/daas-xml"}
        if inst_token.strip():
            headers["X-ELS-Insttoken"] = inst_token
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL, headers=headers, timeout=30.0, follow_redirects=False, transport=transport
        )
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:  # noqa: ANN001
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _fetch_page(self, query: str, start: int, count: int) -> list[ET.Element]:
        # Sequential calls and a conservative delay stay below six requests/sec per client.
        async with self._lock:
            for attempt in range(3):
                try:
                    params = {"query": query, "start": start, "count": count}
                    response = await self._client.get(self.ENDPOINT, params=params)
                except httpx.HTTPError:
                    raise EmbaseError("Embase network request failed") from None
                finally:
                    await asyncio.sleep(0.25)
                status = response.status_code
                if status == 200:
                    return _parse_page(response.content)
                if status in (500, 502, 503, 504) and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                if status in (401, 403):
                    raise EmbaseError(f"Embase HTTP {status}: verify API key, institutional entitlement/IP or token")
                if status == 429:
                    raise EmbaseError("Embase HTTP 429: quota or rate limit exceeded; retry later")
                raise EmbaseError(f"Embase HTTP {status}: API request failed")
        raise EmbaseError("Embase request failed")

    async def probe(self) -> int:
        """One-record access check; returns only the count, not article content."""
        return len(await self._fetch_page("diabetes", 1, 1))

    async def search(
        self, query: str, max_results: int = 100, date_from: int | None = None,
        date_to: int | None = None,
    ) -> list[ET.Element]:
        if not 0 <= max_results <= 500_000:
            raise ValueError("Embase max_results must be between 0 and 500000")
        native_query = _query(query, date_from, date_to)
        records: list[ET.Element] = []
        while len(records) < max_results:
            count = min(200, max_results - len(records))
            page = await self._fetch_page(native_query, len(records) + 1, count)
            records.extend(page[:count])
            if len(page) < count:
                break
        logger.info("Embase returned %d records (requested limit %d)", len(records), max_results)
        return records

    async def search_and_enrich(
        self, query: str, max_results: int = 100, date_from: int | None = None,
        date_to: int | None = None,
    ) -> list[ArticleMetadata]:
        records = await self.search(query, max_results, date_from, date_to)
        return [_article(record) for record in records]
