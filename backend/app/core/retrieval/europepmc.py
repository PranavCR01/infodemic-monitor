"""Europe PMC REST search as a second search engine (T84, design §6; used only with
``routing.RETRIEVAL_V4`` on).

One fixed endpoint (``https://www.ebi.ac.uk/europepmc/webservices/rest/search``), free and
keyless. Europe PMC indexes MEDLINE plus preprints, PMC full text and other sources and ranks
differently from PubMed, so the same concepts can surface records PubMed's relevance order
buries. v4 uses it only to find *identifiers*:

- every query is restricted to ``SRC:MED`` (MEDLINE / PubMed records), so each hit has a PMID;
- the response is read as data only (``resultType=lite``): PMID, DOI, title. Nothing in it is
  followed, executed or shown to a model;
- hits whose PMID or DOI the claim's PubMed pool already has are dropped (de-duplication,
  ``EuropePmcSearcher.retrieve``), and the rest are fetched through the normal PubMed
  retriever (EFetch, cached), so a Europe PMC record has exactly the shape, fields and
  filters of a PubMed one. Its ``query`` is ``europepmc: <query>`` (provenance).

The query string is built by code from sanitised terms (``query_v4.epmc_query``), validated
here again (length, characters), and sent as one parameter. A polite rate (3 requests/s by
default), a timeout, a response-size cap and retries on 429/5xx/transport errors, like the
PubMed client. ``request_count`` counts every HTTP request sent, retries included.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from app.core.retrieval.cache import EMPTY_RESULT_TTL_SECONDS, DEFAULT_TTL_SECONDS
from app.core.retrieval.crossref import normalize_doi

EPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EPMC_HOST = "www.ebi.ac.uk"
USER_AGENT = "infodemic-monitor-retrieval/1.0 (research; no contact)"
MAX_RESPONSE_BYTES = 2_000_000
MAX_QUERY_CHARS = 1000
MAX_PAGE_SIZE = 100  # Europe PMC's limit for one page
DEFAULT_RATE_PER_SECOND = 3.0
SOURCE_FILTER = "SRC:MED"
_PMID_RE = re.compile(r"^\d{1,9}$")
# What code-built queries may contain: words, quoted phrases, field prefixes, parentheses.
_QUERY_RE = re.compile(r"^[\w\s\"'():,.\-/+]+$", re.UNICODE)


class EuropePmcError(RuntimeError):
    pass


class RetryableEuropePmcError(EuropePmcError):
    pass


@dataclass(frozen=True)
class EpmcHit:
    pmid: str
    doi: Optional[str] = None
    title: str = ""


def parse_search(payload: Any) -> tuple[int, list[EpmcHit]]:
    """``(hitCount, hits)`` from a ``resultType=lite`` JSON page; hits without a valid PMID
    are skipped (``SRC:MED`` should leave none)."""
    if not isinstance(payload, dict):
        raise EuropePmcError("Europe PMC returned a non-object")
    results = ((payload.get("resultList") or {}).get("result")) or []
    out: list[EpmcHit] = []
    seen: set[str] = set()
    for r in results if isinstance(results, list) else []:
        if not isinstance(r, dict):
            continue
        pmid = str(r.get("pmid") or "").strip()
        if not _PMID_RE.match(pmid) or pmid in seen:
            continue
        seen.add(pmid)
        title = r.get("title") if isinstance(r.get("title"), str) else ""
        out.append(EpmcHit(pmid=pmid, doi=normalize_doi(r.get("doi")), title=title[:300]))
    try:
        hits = int(payload.get("hitCount") or 0)
    except (TypeError, ValueError):
        hits = len(out)
    return hits, out


def validate_query(query: str) -> str:
    q = re.sub(r"\s+", " ", query or "").strip()
    if not q:
        raise EuropePmcError("empty query")
    if len(q) > MAX_QUERY_CHARS:
        raise EuropePmcError(f"query of {len(q)} characters exceeds {MAX_QUERY_CHARS}")
    if not _QUERY_RE.match(q):
        raise EuropePmcError("query has characters outside the allowed set")
    return q


def _is_retryable(exc: BaseException) -> bool:
    import httpx

    if isinstance(exc, RetryableEuropePmcError):
        return True
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    return False


class EuropePmcClient:
    """``search(query, page_size)`` -> ``(hitCount, [EpmcHit])``. Inject ``http`` (an
    ``httpx.Client``) in tests."""

    def __init__(self, http: Any = None, *, rate_per_second: float = DEFAULT_RATE_PER_SECOND,
                 timeout: float = 15.0, max_attempts: int = 3, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        if http is None:
            import httpx

            http = httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=False)
        self._http = http
        self._interval = 1.0 / rate_per_second
        self._sleep, self._clock = sleep, clock
        self._lock = threading.Lock()
        self._last = -1e9
        self._retrying = dict(stop=stop_after_attempt(max_attempts),
                              wait=wait_exponential(multiplier=1.0, min=1.0, max=8.0),
                              retry=retry_if_exception(_is_retryable), sleep=sleep, reraise=True)
        self.request_count = 0

    def _wait(self) -> None:
        with self._lock:
            wait = self._last + self._interval - self._clock()
            if wait > 0:
                self._sleep(wait)
            self._last = self._clock()

    def _once(self, params: dict) -> tuple[int, list[EpmcHit]]:
        self._wait()
        self.request_count += 1
        resp = self._http.get(EPMC_SEARCH_URL, params=params, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        if len(resp.content) > MAX_RESPONSE_BYTES:
            raise EuropePmcError(f"response of {len(resp.content)} bytes exceeds the cap")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise RetryableEuropePmcError("Europe PMC returned invalid JSON") from exc
        return parse_search(payload)

    def search(self, query: str, page_size: int = 40) -> tuple[int, list[EpmcHit]]:
        q = validate_query(query)
        if SOURCE_FILTER not in q:
            q = f"({q}) AND {SOURCE_FILTER}"
        params = {"query": q, "format": "json", "resultType": "lite",
                  "pageSize": max(1, min(int(page_size), MAX_PAGE_SIZE))}
        for attempt in Retrying(**self._retrying):
            with attempt:
                return self._once(params)
        raise EuropePmcError("unreachable")  # pragma: no cover

    def close(self) -> None:
        self._http.close()


def epmc_search_key(query: str, depth: int) -> str:
    return f"epmc:v1:{depth}:{query}"


class EuropePmcSearcher:
    """Europe PMC search + PubMed fetch, through the retriever's cache.

    ``retrieve(query, depth, exclude)`` returns a ``RetrievalResult`` like
    ``EvidenceRetriever.retrieve``: the hits not already in ``exclude`` (PMIDs and lower-case
    DOIs of the claim's pool), fetched by EFetch and passed through the retriever's filters."""

    def __init__(self, client: EuropePmcClient, retriever: Any, ttl: int = DEFAULT_TTL_SECONDS):
        self.client = client
        self.retriever = retriever
        self.ttl = ttl
        self.searches_sent = 0

    def hits(self, query: str, depth: int) -> tuple[int, list[EpmcHit], bool]:
        key = epmc_search_key(query, depth)
        cached = self.retriever.cache.get(key)
        if cached is not None:
            return int(cached.get("n", 0)), [EpmcHit(**h) for h in cached.get("hits", [])], True
        n, hits = self.client.search(query, depth)
        self.searches_sent += 1
        self.retriever.cache.set(key, {"n": n, "hits": [h.__dict__ for h in hits]},
                                 ttl=self.ttl if hits else EMPTY_RESULT_TTL_SECONDS)
        return n, hits, False

    def retrieve(self, query: str, depth: int, exclude: frozenset[str] = frozenset()):
        from app.core.retrieval.retriever import RetrievalResult, merge_evidence, to_evidence

        before = getattr(self.retriever.client, "request_count", 0)
        n, hits, cached = self.hits(query, depth)
        fresh = [h for h in hits if f"pmid:{h.pmid}" not in exclude and not (h.doi and f"doi:{h.doi}" in exclude)]
        filters = self.retriever.filters
        excluded = {t.lower() for t in filters.exclude_types}
        records, dropped = [], []
        tag = f"europepmc: {query}"
        for art in self.retriever.articles([h.pmid for h in fresh]):
            if excluded & {t.lower() for t in art.publication_types}:
                dropped.append(art.pmid)
                continue
            records.append(to_evidence(art, tag))
        res = RetrievalResult(query=query, records=merge_evidence([], records), pmids_found=len(hits),
                              filtered_out=dropped,
                              network_requests=(getattr(self.retriever.client, "request_count", 0) - before)
                              + (0 if cached else 1))
        res.duplicates = len(hits) - len(fresh)  # type: ignore[attr-defined]
        return res


__all__ = ["EPMC_HOST", "EPMC_SEARCH_URL", "EpmcHit", "EuropePmcClient", "EuropePmcError", "EuropePmcSearcher",
           "SOURCE_FILTER", "epmc_search_key", "parse_search", "validate_query"]
