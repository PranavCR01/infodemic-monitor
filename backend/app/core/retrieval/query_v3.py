"""Retrieval v3: put the claim's referent into its queries, and stop running degenerate ones
(T81, design §6; switch ``routing.RETRIEVAL_V3``, off; it builds on ``RETRIEVAL_V2`` and does
nothing without it).

Why (T81 funnel on T78's real-model tune run, ``evals/reports/T81``): of 64 gold-cited PMIDs
on the 33 verified claims that match a gold claim with one, 50 were never retrieved, 4 were
retrieved and dropped by the reranker, 0 were kept and not cited, and 10 were kept and cited.
So the verifier is not the bottleneck: it cites every gold record it gets. What fails is the
query. The biggest single cause is a claim whose subject is elsewhere in the video and which
T70 marked ``universal``. ``claim_context.planner_hint`` gives the planner nothing for a
universal claim, so "There's no amount that's been shown to be protective" (v69 c4, context
subject *alcohol*, outcome *cancer*) was searched as ``there's protective none``. T73's
offline gain did not carry over partly because its harness gave every claim ``specific``
context.

What v3 changes, on top of v2's question planning:

- **Referent fill for universal claims** (``referent_hint``). A universal claim stays a claim
  about what it says: no population, exposure or amount from context reaches its search (the
  §4 scope guardrail). But the *thing it is about* is not narrowing. So the context's
  ``subject`` and ``outcome`` may fill a side the claim leaves empty (v2's
  ``question_frame`` rules: context never replaces what the claim names). Specific claims get
  v2's full hint, unchanged.
- **Topic referent** (``topic_intervention``). When neither the claim, the video's other
  claims (v1 carry-over) nor the context name an intervention, the video topic's
  intervention fills it, but only when the topic names exactly one ("…automedicar con
  Ozempic (semaglutida)" gives semaglutide; "alcohol, belly fat, fiber" gives none).
- **Degenerate rungs are not run** (``classify_query``). A keyword or bare-claim-words rung
  is rejected when it is stop words and pronouns only (``there's protective none``,
  ``you'll mood``), a fragment with no health concept (``almost months healthier``), or
  untranslated non-English words. Fragments and untranslated rungs are rejected only when
  another rung remains; stop-word-only rungs always are. Rejected rungs are recorded.
- **Rebuilt rung** (``referent_words``): when the question has an intervention but no outcome,
  the intervention AND up to ``REBUILT_MAX_WORDS`` of the claim's own leftover words, so
  "[Almonds] you'll be in a good mood" is searched as ``almond AND mood``.
- **Tier 1 depth** (``TIER1_DEPTH``) is a knob, left at the retriever's 20. The funnel found a
  few gold records at ranks 21-50 of queries that had run, but at depth 50 the extra syntheses
  pushed other gold records past the cap of 10 (fewer claims kept, T81 report), so it is not
  widened.

The reranker scores against the v3 question frame (claim + referent), so "rerank against
claim + context" follows from the same fill. Deterministic, no model call. Every query is
sanitised like v1's.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.core.retrieval.planning import (
    GENERIC_INTERVENTIONS,
    PlannedQuery,
    QueryPlanner,
    _and,
    _quote,
    concept_clause,
    content_words,
    normalize_claim,
    sanitize_query,
)
from app.core.retrieval.question import (
    TIER1_FILTER,
    BundleQuery,
    Question,
    QuestionPlanner,
    V2Plan,
    _sides,
    claim_text_rung,
    find_concepts_v2,
    frame_claim_v2,
    question_frame,
    question_rungs,
)
from app.core.retrieval.schemas import Concept

# PMIDs per Tier 1 query. Measured at 50 (T81 report): more gold records retrieved, fewer kept,
# since the extra syntheses push gold records past the cap of 10. So v3 keeps the retriever's 20;
# the knob stays for a later measurement (``retrieval_recall`` config ``v3_ctx_depth50``).
TIER1_DEPTH = 20
REBUILT_MAX_WORDS = 2
# Context fields a universal claim may use: what it is about, never who or how.
REFERENT_FIELDS = ("subject", "outcome")
# Rung kinds that are free text, not a concept query: the only ones v3 can reject.
TEXT_KINDS = frozenset({"keywords", "claim_text"})

WELL_FORMED = "well_formed"
STOPWORD_PRONOUN = "stopword_pronoun"
FRAGMENT = "fragment"
UNTRANSLATED = "untranslated"
QUERY_CLASSES = (WELL_FORMED, STOPWORD_PRONOUN, FRAGMENT, UNTRANSLATED)

# Function words, pronouns and their contractions, and number words: what is left of a
# claim that names nothing ("there's", "you'll", "none", "million").
_FUNCTION = frozenset(
    """a an and are as at be been but by can could did do does for from had has have he her
    hers him his how i if in into is it its it's itself just me my no none nobody not nothing
    of on one or our ours out she so some than that that's the their theirs them then there
    there's these they they're this those to too up us very was we we're were what what's when
    where which who whom why will with would you you'll you're you've your yours i'm i've i'll
    he's she's we'll they'll let's here here's about also any all less more most much many few
    lot lots ever even only still yet again already almost something anything everything
    someone anyone everyone thing things way ways kind sort really actually basically
    zero two three four five six seven eight nine ten hundred hundreds thousand thousands
    million millions billion billions percent parts per times time months month years year
    weeks week days day later before after""".split()
)
_ENGLISH_OR_UNKNOWN = frozenset({"en", "und", ""})
_TIER1_SUFFIX = f" AND {TIER1_FILTER}"


def strip_tier1(query: str) -> str:
    """The rung a Tier 1 query was made from (``(<rung>) AND <filter>``)."""
    q = query or ""
    if q.endswith(_TIER1_SUFFIX) and q.startswith("("):
        return q[1:-len(_TIER1_SUFFIX) - 1]
    return q


def is_structured(query: str) -> bool:
    """A concept query (MeSH heading or field-tagged terms), not free text."""
    return "[MeSH Terms]" in query or "[tiab]" in query or "[pt]" in query


def meaningful_words(query: str) -> list[str]:
    toks = [t.strip("\"'()") for t in normalize_claim(query).split()]
    return [t for t in toks if t and t not in _FUNCTION and not t.replace(",", "").replace(".", "").isdigit()]


def classify_query(query: str, kind: Optional[str] = None, language: str = "en", translated: bool = False) -> str:
    """``well_formed`` | ``stopword_pronoun`` | ``fragment`` | ``untranslated`` for one query.

    Concept queries (MeSH / field tags) and rungs that are not free text are well formed by
    construction. Free text is classified on its own words: at most one meaningful word is
    ``stopword_pronoun``; non-English words of an untranslated claim are ``untranslated``; no
    health concept of the (v2) lexicon is ``fragment``."""
    q = strip_tier1(query)
    if is_structured(q) or (kind is not None and kind not in TEXT_KINDS):
        return WELL_FORMED
    if len(meaningful_words(q)) <= 1:
        return STOPWORD_PRONOUN
    if (language or "") not in _ENGLISH_OR_UNKNOWN and not translated:
        return UNTRANSLATED
    if not list(find_concepts_v2(normalize_claim(q))):
        return FRAGMENT
    return WELL_FORMED


def referent_hint(ctx, *, specific_hint: Sequence[tuple[str, str]] = ()) -> tuple[tuple[str, str], ...]:
    """The context pairs v3 plans a claim with: v2's hint for a specific claim (unchanged);
    for a universal claim only its grounded ``subject`` and ``outcome`` (what it is about)."""
    if specific_hint:
        return tuple(specific_hint)
    if ctx is None:
        return ()
    out = []
    for f in REFERENT_FIELDS:
        item = getattr(ctx, f, None)
        if item is not None and getattr(item, "text", "").strip():
            out.append((f, item.text))
    return tuple(out)


_NEGATION = frozenset({"not", "no", "isn't", "aren't", "never", "nor", "without", "ni", "sin", "nunca"})
NEGATION_WINDOW = 6  # words before a concept in which a negation means the topic denies it


def _negated(normalized: str, matched: str) -> bool:
    words = normalized.split()
    target = matched.split()
    for i in range(len(words) - len(target) + 1):
        if words[i:i + len(target)] == target:
            if any(w in _NEGATION for w in words[max(0, i - NEGATION_WINDOW):i]):
                return True
    return False


def topic_intervention(topic_text: Optional[str]) -> Optional[Concept]:
    """The video topic's intervention, when it names exactly one (v2 lexicon) that it does not
    deny ("not plaque, cholesterol or calcium" names none); else None."""
    if not topic_text:
        return None
    frame = frame_claim_v2(topic_text)
    norm = normalize_claim(topic_text)
    found: dict[str, Concept] = {}
    for c in (*frame.intervention, *frame.outcome, *frame.population):
        if c.kind == "intervention" and c.key not in GENERIC_INTERVENTIONS:
            if _negated(norm, normalize_claim(c.matched_text or c.label)):
                continue
            found.setdefault(c.key, c)
    return next(iter(found.values())) if len(found) == 1 else None


def _own_intervention(q: Question) -> bool:
    return any(c.kind == "intervention" and c.key not in GENERIC_INTERVENTIONS for c in q.frame.intervention)


def with_topic(q: Question, topic: Optional[Concept]) -> Question:
    """Fill a missing intervention from the topic (what the claim framed as its intervention
    side but is not one moves to the outcome, as v2 does for a context subject)."""
    if topic is None or _own_intervention(q):
        return q
    moved = tuple(c for c in q.frame.intervention if c.kind != "intervention")
    outcome = tuple(c for c in (*moved, *q.frame.outcome) if c.key != topic.key)
    frame = q.frame.model_copy(update={"intervention": (topic,), "outcome": outcome})
    return Question(frame=frame, facets=q.facets, filled=(*q.filled, ("topic", topic.key)))


def rebuilt_rung(q: Question, search_text: str, language: str = "en") -> Optional[PlannedQuery]:
    """Intervention AND the claim's own leftover words, when the question has no outcome."""
    i, o, _ = _sides(q.frame)
    if not i or o:
        return None
    covered: set[str] = set()
    for c in (*q.frame.intervention, *q.frame.population):
        for t in (c.matched_text, c.label, *c.synonyms):
            covered |= set(normalize_claim(t or "").split())
    words = [w for w in content_words(normalize_claim(search_text), language)
             if w not in covered and w not in _FUNCTION and len(w) > 2][:REBUILT_MAX_WORDS]
    if not words:
        return None
    return PlannedQuery(_and([concept_clause(i[0]), *(_quote(w) for w in words)]), "referent_words")


@dataclass(frozen=True)
class V3Plan(V2Plan):
    """A v2 plan plus what v3 decided: the referent pairs used and the rungs rejected."""

    referents: tuple[tuple[str, str], ...] = ()
    rejected: tuple[tuple[str, str, str], ...] = ()  # (query, kind, class)

    def bundle(self, query: str, first_round: bool) -> list[BundleQuery]:
        """v2's bundle; the first round also runs the rebuilt ``referent_words`` rung (Tier 2),
        which stands in for a bare-claim-words rung v3 rejected."""
        out = V2Plan.bundle(self, query, first_round)
        if first_round:
            rb = next((r for r in self.rungs if r.kind == "referent_words"), None)
            if rb is not None and all(b.query != rb.query for b in out):
                out.append(BundleQuery(2, rb.kind, rb.query))
        return out

    def describe(self) -> dict:
        out = super().describe()
        out["v3"] = {"referents": [{"field": f, "text": t} for f, t in self.referents],
                     "rejected": [{"query": q, "kind": k, "class": c} for q, k, c in self.rejected]}
        return out


_CACHE_SIZE = 512


@dataclass
class QuestionPlannerV3:
    """v3 planning: v2's base plan (translation, citation cue, assistant), the question
    completed from referents, degenerate free-text rungs removed. Cached per claim."""

    planner: QueryPlanner = field(default_factory=QueryPlanner)
    _plans: "OrderedDict[tuple, V3Plan]" = field(default_factory=OrderedDict)

    def plan(self, claim_text: str, *, claim_kind: str = "research_question", context: Sequence[str] = (),
             claim_context: Sequence[tuple[str, str]] = (), referents: Sequence[tuple[str, str]] = (),
             topic: Optional[str] = None) -> V3Plan:
        """``claim_context``: v2's hint (specific claims only); ``referents``: what
        ``referent_hint`` returned; ``topic``: the video topic's text."""
        key = (claim_text, claim_kind, tuple(context), tuple(claim_context), tuple(referents), topic)
        hit = self._plans.get(key)
        if hit is not None:
            self._plans.move_to_end(key)
            return hit
        if claim_context:
            base = self.planner.plan(claim_text, claim_kind=claim_kind, context=context,
                                     claim_context=tuple(claim_context))
        else:
            base = self.planner.plan(claim_text, claim_kind=claim_kind, context=context)
        fill = tuple(claim_context) or tuple(referents)
        q = question_frame(base.search_text, context=context, claim_context=fill)
        if not claim_context and q.facets:
            # A universal claim's referent never brings a route or setting with it.
            q = Question(frame=q.frame, facets=(), filled=tuple(x for x in q.filled if x[0] != "exposure"))
        q = with_topic(q, topic_intervention(topic))
        lang = "en" if base.translated else base.language
        rungs: list[PlannedQuery] = [r for r in base.rungs if r.kind == "citation"]
        rungs += question_rungs(q)
        rebuilt = rebuilt_rung(q, base.search_text, lang)
        if rebuilt is not None:
            rungs.append(rebuilt)
        rungs += [r for r in base.rungs if r.kind != "citation"]
        ct = None if base.no_query_reason == "needs_translation" else claim_text_rung(base.search_text, lang)
        if ct is not None:
            rungs.append(ct)
        seen: set[str] = set()
        uniq: list[PlannedQuery] = []
        for r in rungs:
            s = sanitize_query(r.query)
            if s and s not in seen:
                seen.add(s)
                uniq.append(PlannedQuery(s, r.kind))
        classes = {r.query: (classify_query(r.query, r.kind, base.language, base.translated)
                             if r.kind in TEXT_KINDS else WELL_FORMED) for r in uniq}
        keep = [r for r in uniq if classes[r.query] == WELL_FORMED]
        soft = [r for r in uniq if classes[r.query] in (FRAGMENT, UNTRANSLATED)]
        if not keep and soft:
            keep = soft[:1]  # nothing better to run: the least degenerate free text
        kept = {r.query for r in keep}
        out = [r for r in uniq if r.query in kept]
        rejected = tuple((r.query, r.kind, classes[r.query]) for r in uniq if r.query not in kept)
        used = tuple((f, t) for f, t in fill if any(ff == f for ff, _ in q.filled))
        if any(ff == "topic" for ff, _ in q.filled) and topic:
            used = (*used, ("topic", topic))
        plan = V3Plan(base=base, question=q, rungs=tuple(out), referents=used, rejected=rejected)
        self._plans[key] = plan
        if len(self._plans) > _CACHE_SIZE:
            self._plans.popitem(last=False)
        return plan

    def next_query(self, already_run: Sequence[str], suggestions: Sequence[str], plan: V2Plan) -> Optional[str]:
        return QuestionPlanner.next_query(self, already_run, suggestions, plan)  # type: ignore[arg-type]


__all__ = [
    "FRAGMENT", "QUERY_CLASSES", "QuestionPlannerV3", "REFERENT_FIELDS", "STOPWORD_PRONOUN", "TIER1_DEPTH",
    "UNTRANSLATED", "V3Plan", "WELL_FORMED", "classify_query", "is_structured", "rebuilt_rung", "referent_hint",
    "strip_tier1", "topic_intervention", "with_topic",
]
