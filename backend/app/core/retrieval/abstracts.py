"""Fill missing abstracts by EFetch before verification (T73 (c), design §6; switch
``routing.RETRIEVAL_V2``, off).

A record the verifier gets with a title and no abstract can only be judged on its title.
Before verification, v2 asks PubMed again for every kept record without an abstract:

- a PubMed record (``pmid``): EFetch, straight from NCBI (not the record cache, which may
  hold the abstract-less copy);
- a journal article cited by DOI (``journal_doi``, Crossref metadata often has no abstract):
  ESearch ``"<doi>"[doi]`` for its PMID, then EFetch; the fetched record's DOI must match.

The abstract replaces the empty one; the record keeps its ``evidence_id``, source and
everything else, so citations and dedup are unchanged. Each id is tried once per process.
Abstracts are untrusted text (§15), parsed exactly as every EFetch abstract is.

Measured on the T66 stored states (T73 report): the 57 distinct title-only PubMed records
the reranker kept are editorials, letters and comments with no abstract in PubMed, so EFetch
finds none for them; the step matters for DOI-only records and for records that reached the
state through a path without an abstract.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.core.retrieval.pubmed import MAX_PMIDS_PER_FETCH
from app.core.retrieval.schemas import EvidenceRecord, SearchFilters


@dataclass
class FillResult:
    records: list[EvidenceRecord]
    filled: list[str] = field(default_factory=list)  # evidence ids that got an abstract
    missing: list[str] = field(default_factory=list)  # tried; PubMed has no abstract for them
    error: Optional[str] = None  # exception type only


def _needs(rec: EvidenceRecord) -> bool:
    return not (rec.abstract or "").strip() and rec.source in ("pubmed", "journal_doi") and bool(rec.pmid or rec.doi)


class AbstractFiller:
    """EFetch abstracts for title-only records. ``client`` is a ``PubMedClient``."""

    def __init__(self, client) -> None:
        self.client = client
        self._abstract: dict[str, str] = {}  # pmid -> abstract ("" = PubMed has none)
        self._doi_pmid: dict[str, Optional[str]] = {}
        self._doi_of: dict[str, Optional[str]] = {}  # pmid -> the fetched record's DOI

    def _pmid_for(self, doi: str) -> Optional[str]:
        d = doi.lower()
        if d not in self._doi_pmid:
            pmids = self.client.search(f'"{d}"[doi]', 1, SearchFilters())
            self._doi_pmid[d] = pmids[0] if pmids else None
        return self._doi_pmid[d]

    def fill(self, records: Sequence[EvidenceRecord]) -> FillResult:
        records = list(records)
        targets = [r for r in records if _needs(r)]
        if not targets:
            return FillResult(records)
        error = None
        pmid_of: dict[str, Optional[str]] = {}
        try:
            for r in targets:
                pmid_of[r.evidence_id] = r.pmid or (self._pmid_for(r.doi) if r.doi else None)
            todo = sorted({p for p in pmid_of.values() if p and p not in self._abstract})
            for i in range(0, len(todo), MAX_PMIDS_PER_FETCH):
                for art in self.client.fetch(todo[i:i + MAX_PMIDS_PER_FETCH]):
                    self._abstract[art.pmid] = (art.abstract or "").strip()
                    self._doi_of[art.pmid] = (art.doi or "").lower() or None
            for p in todo:
                self._abstract.setdefault(p, "")
        except Exception as exc:  # noqa: BLE001 - the claim goes on with what it has
            error = type(exc).__name__
        out, filled, missing = [], [], []
        for r in records:
            p = pmid_of.get(r.evidence_id)
            text = self._abstract.get(p, "") if p else ""
            if r.source == "journal_doi" and p is not None and self._doi_of.get(p) != (r.doi or "").lower():
                text = ""  # the PubMed record must be the article the DOI names
            if r in targets and p is not None and p in self._abstract:
                if text:
                    out.append(r.model_copy(update={"abstract": text}))
                    filled.append(r.evidence_id)
                    continue
                missing.append(r.evidence_id)
            out.append(r)
        return FillResult(out, filled, missing, error)


__all__ = ["AbstractFiller", "FillResult"]
