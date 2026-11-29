"""Retrieval v2 planning: the claim as a PICO question, and the evidence tiers searched
for it (T73, design §6; switch ``routing.RETRIEVAL_V2``, off).

Why (T72, 18 tune videos): 23 of 26 decisive central claims that ended INSUFFICIENT never
retrieved a record the golden set cites. Most claims get exactly one search round (a second
runs only when the first is empty or the critic asks), and that round ran the narrowest rung
of the v1 ladder. The records gold cites are mostly systematic reviews and meta-analyses,
and many claims are fragments whose subject is elsewhere in the video ("reduce el riesgo de
un derrame cerebral" about semaglutide).

What v2 plans, per claim:

- **The question.** The claim's PICO frame (v1 rules plus a few extra lexicon entries,
  ``EXTRA_LEXICON``), completed from its grounded T70 context when it has some: the
  context's subject fills a missing intervention (or a missing condition), its population,
  outcome and exposure route fill what the claim does not name. ``question_frame`` returns
  it; the reranker scores papers against it too ("reranker scores claim + context").
- **The ladder.** citation lookup (v1, when the claim cites a study) -> the question
  (intervention AND outcome AND population AND route) -> the question's core
  (intervention AND outcome) -> the v1 rungs -> the bare claim words last (``claim_text``).
- **Tiers.** Tier 1 is the same query restricted to systematic reviews, meta-analyses,
  guidelines and the Cochrane Database (``TIER1_FILTER``); Tier 2 is the query as is.
  Tier 0 (prior fact-checks) is ``fact_check.py``.
- **The first round is a bundle** (``first_round_bundle``): Tier 1 of the question, Tier 1
  of its core, Tier 2 of the question and the bare claim words. Later rounds (empty search
  or critic) run the next rung at both tiers.

Deterministic, no model call. Every query is sanitised like v1's (``sanitize_query``).
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.core.retrieval.mesh import LexiconEntry, _compile, _e, find_concepts
from app.core.retrieval.planning import (
    PlannedQuery,
    QueryPlanner,
    SearchPlan,
    _and,
    _or,
    _quote,
    _with_context,
    concept_clause,
    content_words,
    context_facets,
    frame_claim,
    sanitize_query,
)
from app.core.retrieval.schemas import ClaimFrame, Concept

# Tier 1: evidence syntheses and guidance (PubMed publication types, plus the Cochrane
# Database by journal, since not every Cochrane review is tagged as a systematic review).
TIER1_FILTER = ('("systematic review"[pt] OR "meta-analysis"[pt] OR guideline[pt] OR '
                '"practice guideline"[pt] OR "Cochrane Database Syst Rev"[ta])')
CLAIM_TEXT_MAX_WORDS = 6
# Rung kinds that are not topic searches: no Tier 1 variant is run for them.
_NO_TIER1 = frozenset({"citation", "claim_text", "keywords", "critic"})

# Common health concepts the v1 lexicon lacks, used only by v2 (adding them to the v1
# lexicon would change v1 queries). Grown from the T72 tune videos' claims; T73's report
# shows recall separately for videos these were not drawn from.
EXTRA_LEXICON: tuple[LexiconEntry, ...] = (
    _e("processed_meat", "intervention", ["processed meat", "processed meats", "red meat", "red meats",
       "bacon", "hot dogs", "deli meat", "sausages", "carne procesada", "carnes procesadas", "carne roja"],
       "Red Meat", ["processed meat", "red meat"], "Meat"),
    _e("colonoscopy", "intervention", ["colonoscopy", "colonoscopies", "colonoscopia"], "Colonoscopy",
       ["colonoscopy"], "Mass Screening"),
    _e("colorectal_cancer", "condition", ["colon cancer", "colorectal cancer", "bowel cancer", "polyp", "polyps",
       "cáncer de colon"], "Colorectal Neoplasms", ["colorectal cancer", "colon cancer"], "Neoplasms"),
    _e("breast_cancer", "condition", ["breast cancer", "cáncer de mama"], "Breast Neoplasms",
       ["breast cancer"], "Neoplasms"),
    _e("myocardial_infarction", "condition", ["heart attack", "heart attacks", "ataque cardíaco",
       "ataques cardíacos", "ataque al corazón", "infarto", "myocardial infarction"], "Myocardial Infarction",
       ["myocardial infarction", "heart attack"], "Cardiovascular Diseases"),
    _e("linoleic_acid", "intervention", ["linoleic acid", "omega-6", "omega 6"], "Linoleic Acid",
       ["linoleic acid", "omega-6"], "Fatty Acids"),
    _e("butyrate", "outcome", ["butyrate", "short-chain fatty acids", "short chain fatty acids"],
       "Fatty Acids, Volatile", ["butyrate", "short-chain fatty acids"]),
    _e("vegetables", "intervention", ["vegetables", "veggies", "fruits and vegetables", "verduras", "vegetales"],
       "Vegetables", ["vegetables", "vegetable intake"], "Diet"),
    _e("diet", "intervention", ["diet", "dieta", "dietary changes", "gluten-free diet", "casein-free diet"],
       "Diet", ["diet"]),
    _e("weight_regain", "outcome", ["regain", "weight regain", "regain weight", "regresar a tu peso",
       "recuperar el peso"], "Weight Gain", ["weight regain"], "Body Weight"),
    _e("dental_health", "outcome", ["teeth", "tooth", "tooth decay", "cavities", "dientes", "caries"],
       "Dental Caries", ["dental caries", "tooth decay"], "Tooth Diseases"),
    _e("body_fat", "condition", ["excess body fat", "body fat", "body fatness", "grasa corporal"], "Obesity",
       ["obesity", "body fatness"], "Nutritional and Metabolic Diseases"),
    _e("mortality", "outcome", ["death", "deaths", "mortality", "muerte", "lives saved", "die"], "Mortality",
       ["mortality"]),
    # Spellings the v1 entries miss (same key, so the same concept).
    _e("brain_tumor", "condition", ["brain tumour", "brain cancer", "tumor cerebral", "tumores cerebrales"],
       "Brain Neoplasms", ["brain tumor", "meningioma"], "Neoplasms"),
    _e("muscle_symptoms", "outcome", ["muscle pain", "síntomas musculares", "muscle symptoms", "myalgia",
       "dolor muscular"], "Myalgia", ["muscle symptoms", "myalgia"], "Musculoskeletal Pain"),
)
_V2_PATTERNS = sorted([*_compile(), *_compile(EXTRA_LEXICON)], key=lambda p: -len(p[2]))


def find_concepts_v2(normalized_text: str):
    """v1 lexicon plus ``EXTRA_LEXICON``, longest phrase first (same rules as v1)."""
    return find_concepts(normalized_text, _V2_PATTERNS)


def frame_claim_v2(claim_text: str) -> ClaimFrame:
    return frame_claim(claim_text, matcher=find_concepts_v2)


def tier1(query: str) -> str:
    """The query restricted to Tier 1 (reviews, meta-analyses, guidelines, Cochrane)."""
    return f"({query}) AND {TIER1_FILTER}"


@dataclass(frozen=True)
class Question:
    """The claim as a PICO question: its frame completed from context, and what was used."""

    frame: ClaimFrame
    facets: tuple[tuple[str, str], ...] = ()  # (route name, PubMed clause) from the context
    filled: tuple[tuple[str, str], ...] = ()  # (context field, concept key or facet) used

    @property
    def interventions(self) -> list[Concept]:
        return list(self.frame.intervention)

    def describe(self) -> dict:
        f = self.frame
        return {"intervention": [c.key for c in f.intervention], "outcome": [c.key for c in f.outcome],
                "population": [c.key for c in f.population], "route": [n for n, _ in self.facets],
                "from_context": [{"field": a, "value": b} for a, b in self.filled]}


def _concepts_of(text: str) -> ClaimFrame:
    return frame_claim_v2(text)


def question_frame(search_text: str, *, context: Sequence[str] = (),
                   claim_context: Sequence[tuple[str, str]] = ()) -> Question:
    """The claim's PICO frame (v2 lexicon), with v1's carry-over of the video's main
    intervention, completed from the claim's grounded context (``claim_context``: T70's
    ``(field, text)`` pairs; empty for a universal claim or with T70 off). The context only
    fills a side the claim leaves empty; it never replaces what the claim names."""
    frame = frame_claim_v2(search_text)
    frame, _ = _with_context(frame, [c for c in context if c != search_text])
    texts = dict(claim_context)
    filled: list[tuple[str, str]] = []
    upd: dict = {}
    if texts.get("subject"):
        # The context names a narrower heading of a generic term the claim uses ("these
        # types of tumors" in a video about brain tumours): the narrower one is meant.
        sub = _concepts_of(texts["subject"])
        narrower = {c.parent_mesh: c for c in (*sub.intervention, *sub.outcome) if c.parent_mesh}
        for side in ("intervention", "outcome"):
            cur = getattr(frame, side)
            new = tuple(narrower.get(c.mesh, c) if c.mesh else c for c in cur)
            if new != cur:
                upd[side] = new
                filled += [("subject", n.key) for n, o in zip(new, cur) if n is not o]
        if upd:
            frame = frame.model_copy(update=upd)
            upd = {}
    own_i = [c for c in frame.intervention if c.kind == "intervention" and c.key not in ("injection", "oral_drops")]
    if not own_i and texts.get("subject"):
        sub = _concepts_of(texts["subject"])
        si = [c for c in (*sub.intervention, *sub.outcome) if c.kind == "intervention"]
        if si:
            upd["intervention"] = (si[0],)
            filled.append(("subject", si[0].key))
            # What the claim framed as its "intervention" side but is not one (a condition
            # before the verb) belongs with the outcome.
            moved = tuple(c for c in frame.intervention if c.kind != "intervention")
            if moved:
                upd["outcome"] = (*moved, *frame.outcome)
    out_now = upd.get("outcome", frame.outcome)
    if texts.get("subject") and not any(c.kind in ("condition", "outcome") for c in (*out_now, *frame.intervention)):
        sub = _concepts_of(texts["subject"])
        sc = [c for c in (*sub.intervention, *sub.outcome) if c.kind in ("condition", "outcome")]
        if sc:
            upd["outcome"] = (*out_now, sc[0])
            filled.append(("subject", sc[0].key))
    out_now = upd.get("outcome", frame.outcome)
    if texts.get("outcome") and not out_now:
        oc = _concepts_of(texts["outcome"])
        cs = [c for c in (*oc.outcome, *oc.intervention) if c.kind in ("condition", "outcome")]
        if cs:
            upd["outcome"] = (cs[0],)
            filled.append(("outcome", cs[0].key))
    if texts.get("population") and not frame.population:
        pop = _concepts_of(texts["population"]).population
        if pop:
            upd["population"] = (pop[0],)
            filled.append(("population", pop[0].key))
    facets = tuple(context_facets(list(claim_context)))
    filled += [("exposure", n) for n, _ in facets]
    if upd:
        frame = frame.model_copy(update=upd)
    return Question(frame=frame, facets=facets, filled=tuple(filled))


def _sides(frame: ClaimFrame) -> tuple[list[Concept], list[Concept], list[Concept]]:
    i, o = list(frame.intervention), list(frame.outcome)
    if i and o and all(c.kind != "intervention" for c in i) and any(c.kind == "intervention" for c in o):
        i, o = o, i  # passive voice, as v1
    return i, o, list(frame.population)


def question_rungs(q: Question) -> list[PlannedQuery]:
    """The question, then its core (intervention AND outcome), then one side alone when
    the claim has only one."""
    i, o, p = _sides(q.frame)
    # A list of outcomes ("inflammation, heart disease, obesity") or of exposures ("birth
    # control pills or hormone replacement therapy") is a list of alternatives: ORed.
    # The question proper asks about the first exposure the claim names.
    i_first = concept_clause(i[0]) if i else ""
    i_any = _or([concept_clause(c) for c in i])
    oc = _or([concept_clause(c) for c in o])
    pc = _and([concept_clause(c) for c in p])
    route = [c for _, c in q.facets]
    out: list[PlannedQuery] = []
    if i and o:
        out.append(PlannedQuery(_and([i_first, oc, pc, *route]), "question"))
        out.append(PlannedQuery(_and([i_any, oc]), "question_core"))
    elif i:
        # No outcome: what the claim names together is searched together, as v1 does
        # ("benzene ... sunscreen" is benzene AND sunscreen).
        i_all = _and([concept_clause(c) for c in i])
        out.append(PlannedQuery(_and([i_all, pc, *route]), "question"))
        out.append(PlannedQuery(i_all, "question_core"))
    elif o:
        out.append(PlannedQuery(_and([oc, pc, *route]), "question"))
        out.append(PlannedQuery(oc, "question_core"))
    return out


def claim_text_rung(search_text: str, language: str = "en") -> Optional[PlannedQuery]:
    """The bare claim: its content words (v1's filter of stop words, filler and numbers),
    at most ``CLAIM_TEXT_MAX_WORDS``, left to PubMed's automatic term mapping."""
    from app.core.retrieval.planning import normalize_claim

    words = content_words(normalize_claim(search_text), language)[:CLAIM_TEXT_MAX_WORDS]
    if len(words) < 2:
        return None
    return PlannedQuery(" ".join(_quote(w) for w in words), "claim_text")


@dataclass(frozen=True)
class BundleQuery:
    tier: int
    kind: str
    query: str


@dataclass(frozen=True)
class V2Plan:
    """v1's plan (language, translation, citation cue ...) plus the v2 question and ladder."""

    base: SearchPlan
    question: Question
    rungs: tuple[PlannedQuery, ...]

    def kind_of(self, query: str) -> Optional[str]:
        return next((r.kind for r in self.rungs if r.query == query), None)

    def bundle(self, query: str, first_round: bool) -> list[BundleQuery]:
        """What a round runs for its ``query`` (the rung ``plan_retrieval`` chose)."""
        kind = self.kind_of(query) or "critic"
        out: list[BundleQuery] = []
        if first_round:
            qs = [r for r in self.rungs if r.kind in ("question", "question_core")]
            for r in qs:
                out.append(BundleQuery(1, r.kind, tier1(r.query)))
            out.append(BundleQuery(2, kind, query))
            ct = next((r for r in self.rungs if r.kind == "claim_text"), None)
            if ct is not None:
                out.append(BundleQuery(2, ct.kind, ct.query))
        else:
            if kind not in _NO_TIER1:
                out.append(BundleQuery(1, kind, tier1(query)))
            out.append(BundleQuery(2, kind, query))
        seen: set[str] = set()
        uniq = []
        for b in out:
            q = sanitize_query(b.query)
            if q and q not in seen:
                seen.add(q)
                uniq.append(BundleQuery(b.tier, b.kind, q))
        return uniq

    def describe(self) -> dict:
        return {**self.base.describe(), "v2": {"question": self.question.describe(),
                                               "rungs": [{"kind": r.kind, "query": r.query} for r in self.rungs]}}


_CACHE_SIZE = 512


@dataclass
class QuestionPlanner:
    """v2 planning on top of a v1 ``QueryPlanner`` (which keeps translation, the citation
    cue and the search assistant). Cached per claim like v1."""

    planner: QueryPlanner = field(default_factory=QueryPlanner)
    _plans: "OrderedDict[tuple, V2Plan]" = field(default_factory=OrderedDict)

    def plan(self, claim_text: str, *, claim_kind: str = "research_question", context: Sequence[str] = (),
             claim_context: Sequence[tuple[str, str]] = ()) -> V2Plan:
        key = (claim_text, claim_kind, tuple(context), tuple(claim_context))
        hit = self._plans.get(key)
        if hit is not None:
            self._plans.move_to_end(key)
            return hit
        if claim_context:
            base = self.planner.plan(claim_text, claim_kind=claim_kind, context=context,
                                     claim_context=tuple(claim_context))
        else:
            base = self.planner.plan(claim_text, claim_kind=claim_kind, context=context)
        q = question_frame(base.search_text, context=context, claim_context=claim_context)
        lang = "en" if base.translated else base.language
        rungs: list[PlannedQuery] = [r for r in base.rungs if r.kind == "citation"]
        rungs += question_rungs(q)
        rungs += [r for r in base.rungs if r.kind != "citation"]
        ct = None if base.no_query_reason == "needs_translation" else claim_text_rung(base.search_text, lang)
        if ct is not None:
            rungs.append(ct)
        seen: set[str] = set()
        out: list[PlannedQuery] = []
        for r in rungs:
            s = sanitize_query(r.query)
            if s and s not in seen:
                seen.add(s)
                out.append(PlannedQuery(s, r.kind))
        plan = V2Plan(base=base, question=q, rungs=tuple(out))
        self._plans[key] = plan
        if len(self._plans) > _CACHE_SIZE:
            self._plans.popitem(last=False)
        return plan

    def next_query(self, already_run: Sequence[str], suggestions: Sequence[str], plan: V2Plan) -> Optional[str]:
        """Critic suggestions first (sanitised), then the next rung no round has run (in
        any bundle). ``None`` when the ladder is used up."""
        done = set(already_run)
        for s in suggestions:
            q = sanitize_query(s)
            if q and q not in done:
                return q
        for r in plan.rungs:
            if r.query not in done:
                return r.query
        return None


# ------------------------------------------------------------------ claim relation

# A claim that says X causes / raises the risk of Y (T72 v95 c7: "the most common
# environmental risk factor for these tumors is ionizing radiation" drew radiotherapy and
# tumour-biology papers). Read by the v2 reranker's drift check.
_CAUSAL_RE = re.compile(
    r"(?<![\w-])(?:causes?|caused|causing|leads? to|linked to|risk factor|risk factors|risk of|raises the risk|"
    r"increases? (?:the |your )?risk|gives you|triggers?|carcinogen\w*|associated with|causa|causan|provoca|"
    r"provocan|factor de riesgo|riesgo de|darte|da cáncer|trae)(?![\w-])")
_THERAPEUTIC_RE = re.compile(
    r"(?<![\w-])(?:cures?|cured|treats?|treated|heals?|reverses?|prevents?|protects?|fights?|kills?|reduces?|"
    r"lowers?|improves?|helps?|cura|curan|trata|previene|reduce|reducen|mejora|ayuda)(?![\w-])")


def claim_relation(text: str) -> str:
    """``causal`` (X causes / raises the risk of Y), ``therapeutic`` (X treats / prevents
    Y), ``both`` or ``other``, from fixed verb cues on the normalised claim."""
    from app.core.retrieval.planning import normalize_claim

    t = normalize_claim(text)
    c, th = bool(_CAUSAL_RE.search(t)), bool(_THERAPEUTIC_RE.search(t))
    return "both" if c and th else "causal" if c else "therapeutic" if th else "other"


__all__ = [
    "BundleQuery", "CLAIM_TEXT_MAX_WORDS", "EXTRA_LEXICON", "Question", "QuestionPlanner", "TIER1_FILTER",
    "V2Plan", "claim_relation", "claim_text_rung", "find_concepts_v2", "frame_claim_v2", "question_frame",
    "question_rungs", "tier1",
]
