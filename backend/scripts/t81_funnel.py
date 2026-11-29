"""T81 (a): where the gold-cited records are lost on T78's real-model tune run. No model calls.

Scope: every verified claim in T78's stored states (``evals/reports/T78/videos/*.json`` on
``origin/eval/T78``, read with ``git show``; nothing copied). System claims are matched to gold
claims with T72's automatic matcher, as T80 did (no manual overrides). TUNE only: videos.csv is
filtered on ``split == "tune"`` before anything else is read, and every video is asserted tune.

Per gold-cited PMID of a matched claim, one stage:

- ``never``: in no pool (retrieved, library, find-study) and not kept;
- ``dropped``: retrieved, not among the records passed to the verifier (rerank threshold or cap);
- ``kept_not_cited``: kept, cited by neither side of the verdict;
- ``cited``: kept and cited.

Per query the claim ran (``retrieval_v2_trail``, Tier 1 wrapper stripped, deduplicated), one class
(``query_v3.classify_query`` plus two claim-level checks):

- ``stopword_pronoun`` / ``fragment`` / ``untranslated``: free text only (``classify_query``);
- ``lost_subject``: a concept query that leaves out the claim's referent: the T70 context's
  subject or outcome (any scope) or the topic's single intervention, when the claim's own words
  do not name it and no query of the claim carries it;
- ``wrong_concept``: hand-labelled (``WRONG_CONCEPT``, the reason is recorded);
- ``well_formed``: the rest.

Dropped records are explained by replaying the reranker on the stored pool (the script checks that
the replay reproduces the stored kept list). ``--live`` also re-runs every query the claim ran at
depth 200 (NCBI E-utilities through a file cache) to find where each never-retrieved record ranks,
and fetches the gold records' titles.

    python scripts/t81_funnel.py --out ../evals/reports/T81 [--live --cache /tmp/t81_cache.json]
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

DATASET = REPO / "research" / "claim-level" / "dataset"
T78_REF = "origin/eval/T78"
T78_PATH = "evals/reports/T78/videos"
T72_ANALYSIS = REPO / "evals" / "reports" / "T72_error_analysis" / "analysis.json"
STAGES = ("never", "dropped", "kept_not_cited", "cited")
LOST_SUBJECT = "lost_subject"
WRONG_CONCEPT_CLASS = "wrong_concept"
CLASS_ORDER = ("stopword_pronoun", "fragment", "untranslated", LOST_SUBJECT, WRONG_CONCEPT_CLASS, "well_formed")

# Read by eye from the claim and its queries; the only hand labels in the funnel.
WRONG_CONCEPT = {
    ("v71", "c1"): "the claim denies calcium/cholesterol blockage and blames clots; the concept query searches "
                   "calcium AND cardiovascular disease (the negated terms), not thrombosis",
    ("v71", "c3"): "'the biggest trigger of a clot is not cholesterol, not calcium': searched as calcium AND "
                   "(coagulation OR cholesterol), the negated terms",
}


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tune_rows() -> tuple[dict[str, dict], dict[str, list[dict]]]:
    videos = {r["video_id"]: r for r in csv.DictReader(io.StringIO((DATASET / "videos.csv").read_text("utf-8")))
              if (r.get("split") or "").strip() == "tune"}  # test rows are dropped unread
    claims: dict[str, list[dict]] = {}
    for r in csv.DictReader(io.StringIO((DATASET / "claims.csv").read_text("utf-8"))):
        if r.get("video_id") in videos:
            claims.setdefault(r["video_id"], []).append(r)
    assert all(videos[v]["split"] == "tune" for v in claims)
    return videos, claims


def t78_video_ids() -> list[str]:
    out = subprocess.run(["git", "ls-tree", "--name-only", f"{T78_REF}:{T78_PATH}"], cwd=REPO,
                         capture_output=True, text=True, check=True).stdout.split()
    return sorted((Path(x).stem for x in out if x.endswith(".json")), key=lambda v: int(v[1:]))


def load_t78(vid: str, t78_dir: str | None = None) -> dict:
    if t78_dir:
        return json.loads((Path(t78_dir) / f"{vid}.json").read_text())
    return json.loads(subprocess.run(["git", "show", f"{T78_REF}:{T78_PATH}/{vid}.json"], cwd=REPO,
                                     capture_output=True, text=True, check=True).stdout)


def t66_videos() -> set[str]:
    return set(json.loads(T72_ANALYSIS.read_text())["videos"])


# ------------------------------------------------------------------ query classes


def run_queries(state, cid: str) -> list[tuple[str, str]]:
    """(rung, kind) per distinct query the claim ran, Tier 1 wrapper stripped, in order."""
    from app.core.retrieval.query_v3 import strip_tier1

    seen, out = set(), []
    for rnd in (state.get("retrieval_v2_trail") or {}).get(cid, []):
        for q in rnd.queries:
            base = strip_tier1(q.query)
            if base not in seen:
                seen.add(base)
                out.append((base, q.kind))
    return out


def referent_concepts(state, cid: str) -> list[tuple[str, object]]:
    """(source, concept) the claim refers to: its T70 subject / outcome (any scope) and the
    topic's single intervention."""
    from app.core.retrieval.query_v3 import topic_intervention
    from app.core.retrieval.question import frame_claim_v2

    out = []
    ctx = (state.get("claim_contexts") or {}).get(cid)
    for f in ("subject", "outcome"):
        item = getattr(ctx, f, None) if ctx is not None else None
        if item is not None:
            fr = frame_claim_v2(item.text)
            for c in (*fr.intervention, *fr.outcome):
                if c.kind in ("intervention", "condition", "outcome"):
                    out.append((f, c))
    topic = state.get("video_topic")
    t = topic_intervention(getattr(topic, "text", None) if topic is not None else None)
    if t is not None:
        out.append(("topic", t))
    return out


def _carries(query: str, concept) -> bool:
    q = query.lower()
    terms = [concept.mesh, concept.label, *concept.synonyms]
    return any(t and t.lower() in q for t in terms)


def classify_claim_queries(state, claim, plan_language: str, translated: bool) -> dict:
    from app.core.retrieval.query_v3 import classify_query
    from app.core.retrieval.question import frame_claim_v2

    cid = claim.claim_id
    queries = run_queries(state, cid)
    own = frame_claim_v2(claim.claim_text)
    own_concepts = (*own.intervention, *own.outcome, *own.population)
    own_keys = {c.key for c in own_concepts}
    has_i = any(c.kind == "intervention" for c in own_concepts)
    has_o = any(c.kind in ("condition", "outcome") for c in own_concepts)
    # Only a side the claim leaves empty can lose its referent (v3's fill rule).
    lost = [(src, c.key) for src, c in referent_concepts(state, cid)
            if c.key not in own_keys and not (has_i if c.kind == "intervention" else has_o)
            and not any(_carries(q, c) for q, _ in queries)]
    wrong = WRONG_CONCEPT.get((state.get("video_id"), cid))
    rows = []
    for q, kind in queries:
        cls = classify_query(q, kind, plan_language, translated)
        if cls == "well_formed" and lost:
            cls = LOST_SUBJECT
        elif cls == "well_formed" and wrong:
            cls = WRONG_CONCEPT_CLASS
        rows.append({"query": q, "kind": kind, "class": cls})
    worst = min((r["class"] for r in rows), key=CLASS_ORDER.index, default="no_query")
    best = max((r["class"] for r in rows), key=CLASS_ORDER.index, default="no_query")
    return {"queries": rows, "lost_referents": lost, "wrong_concept": wrong, "worst": worst, "best": best}


# ------------------------------------------------------------------ funnel


def screen_only(segment_ids, gold_row: dict | None) -> bool:
    """Lead decision 2026-11-29 (OCR is not used in production): a claim whose only source is
    on-screen text, i.e. the system claim cites only ``o*`` segments or its gold claim has
    ``claim_source == "screen"``. Reported separately, not in headline numbers."""
    ids = list(segment_ids or [])
    return bool(ids) and all(str(x).startswith("o") for x in ids) or (gold_row or {}).get("claim_source") == "screen"


def replay_rerank(state, claim):
    """The v2 reranker on the stored pool, as T78 ran it (RETRIEVAL_V2 + CLAIM_CONTEXT on)."""
    from app.core.graph import claim_context as cx
    from app.core.graph import routing as rt
    from app.core.retrieval.question import QuestionPlanner
    from app.core.retrieval.rerank import Reranker

    saved = rt.RETRIEVAL_V2, rt.CLAIM_CONTEXT
    rt.RETRIEVAL_V2, rt.CLAIM_CONTEXT = True, True
    try:
        hint = cx.planner_hint(cx.context_of(state, claim.claim_id))
        frame = QuestionPlanner().plan(claim.claim_text, claim_kind=claim.claim_kind,
                                       context=tuple(c.claim_text for c in state["claims"]),
                                       claim_context=hint).question.frame
        return Reranker().rerank(claim.claim_text, state["retrieved_evidence"][claim.claim_id], claim.claim_kind,
                                 frame=frame, v2=True)
    finally:
        rt.RETRIEVAL_V2, rt.CLAIM_CONTEXT = saved


def funnel(t78_dir: str | None = None) -> dict:
    from pydantic import TypeAdapter

    from app.core.graph.state import PipelineState
    from app.core.retrieval.rerank import Reranker
    from app.evaluation.retrieval_recall import gold_pmids

    t72 = _load("t72", REPO / "evals" / "reports" / "T72_error_analysis" / "analyze_t72.py")
    ta = TypeAdapter(PipelineState)
    videos, gold = tune_rows()
    t66 = t66_videos()
    records, claims_out = [], []
    for vid in t78_video_ids():
        assert videos[vid]["split"] == "tune", vid
        state = ta.validate_python(load_t78(vid, t78_dir)["state"])
        state["video_id"] = vid
        matches = t72.match_video(vid, list(state.get("claims") or []), gold.get(vid, []), False)
        by_id = {g["claim_id"]: g for g in gold.get(vid, [])}
        for claim in state.get("claims") or []:
            cid = claim.claim_id
            v = (state.get("verification_results") or {}).get(cid)
            if v is None:
                continue
            first = ((state.get("search_trail") or {}).get(cid) or [None])[0]
            plan = (first.plan or {}) if first is not None else {}
            qc = classify_claim_queries(state, claim, plan.get("language") or "en", bool(plan.get("translated")))
            gid = (matches.get(cid) or {}).get("gold")
            g = by_id.get(gid) if gid else None
            pm = gold_pmids(g["evidence_supporting"], g["evidence_contradicting"]) if g else []
            pool = {e.pmid for k in ("retrieved_evidence", "library_evidence", "found_study_evidence")
                    for e in (state.get(k) or {}).get(cid) or [] if e.pmid}
            kept = [e.pmid for e in (state.get("reranked_evidence") or {}).get(cid) or []]
            cited = {x.removeprefix("ev_") for x in (*v.supporting_evidence_ids, *v.contradicting_evidence_ids)}
            rerank = None
            row = {"video": vid, "claim": cid, "group": "t66" if vid in t66 else "other_tune",
                   "text": claim.claim_text, "verdict": v.verdict.value, "gold_claim": gid,
                   "gold_verdict": g["claim_verdict"] if g else None, "gold_pmids": pm,
                   "language": plan.get("language"), "n_pool": len(pool), "n_kept": len(kept),
                   "screen_only": screen_only(claim.source_segment_ids, g), **qc}
            claims_out.append(row)
            for p in pm:
                stage = ("never" if p not in pool and p not in kept else "dropped" if p not in kept
                         else "kept_not_cited" if p not in cited else "cited")
                rec = {"video": vid, "claim": cid, "group": row["group"], "gold_claim": gid, "pmid": p,
                       "screen_only": row["screen_only"],
                       "stage": stage, "claim_worst_query": qc["worst"], "claim_best_query": qc["best"]}
                if stage == "dropped":
                    rerank = rerank or replay_rerank(state, claim)
                    assert [e.pmid for e in rerank.kept] == kept, f"rerank replay differs on {vid} {cid}"
                    pos = next(i for i, s in enumerate(rerank.scored) if s.record.pmid == p)
                    s = rerank.scored[pos]
                    thr = Reranker().config.min_relevance
                    rec.update(rerank_position=pos + 1, relevance=s.relevance,
                               drop_reason="below_threshold" if s.relevance < thr else "over_cap")
                records.append(rec)
    return {"records": records, "claims": claims_out}


def live_depth(res: dict, cache_path: Path, t78_dir: str | None = None, depth: int = 200) -> dict:
    """Rank of each never-retrieved / dropped gold record in the claim's own queries at ``depth``."""
    from pydantic import TypeAdapter
    from t73_gold_recall import FileCache

    from app.core.graph.state import PipelineState
    from app.core.retrieval.pubmed import PubMedClient
    from app.core.retrieval.retriever import EvidenceRetriever

    ta = TypeAdapter(PipelineState)
    cache = FileCache(cache_path)
    client = PubMedClient(api_key=os.environ.get("NCBI_API_KEY", ""))
    deep = EvidenceRetriever(client, cache, max_results=depth)
    states: dict = {}
    try:
        arts = {a.pmid: a for a in deep.articles(sorted({r["pmid"] for r in res["records"]}))}
        for r in res["records"]:
            a = arts.get(r["pmid"])
            r["gold_title"] = a.title if a else None
            r["gold_types"] = list(a.publication_types) if a else []
            if r["stage"] not in ("never", "dropped"):
                continue
            if r["video"] not in states:
                states[r["video"]] = ta.validate_python(load_t78(r["video"], t78_dir)["state"])
            st = states[r["video"]]
            ranks = []
            for rnd in (st.get("retrieval_v2_trail") or {}).get(r["claim"], []):
                for q in rnd.queries:
                    pm = deep.search(q.query)
                    ranks.append(pm.index(r["pmid"]) + 1 if r["pmid"] in pm else None)
            found = [x for x in ranks if x]
            r["live_best_rank_at_200"] = min(found) if found else None
    finally:
        cache.save()
    return {"depth": depth, "requests": client.request_count}


def summarise(res: dict) -> dict:
    """Headline: claims whose source is speech (screen-only claims excluded, lead 2026-11-29);
    ``screen_only`` and ``all_including_screen_only`` are reported beside it."""
    out = _summarise({"records": [r for r in res["records"] if not r["screen_only"]],
                      "claims": [c for c in res["claims"] if not c["screen_only"]]})
    out["screen_only"] = {"claims": [f"{c['video']} {c['claim']}" for c in res["claims"] if c["screen_only"]],
                          "stages": dict(Counter(r["stage"] for r in res["records"] if r["screen_only"]))}
    out["all_including_screen_only"] = {k: v for k, v in _summarise(res).items()
                                        if k in ("gold_records", "matched_claims_with_gold_pmid", "stages")}
    return out


def _summarise(res: dict) -> dict:
    recs, claims = res["records"], res["claims"]
    n = len(recs)
    stages = Counter(r["stage"] for r in recs)
    out = {"gold_records": n, "matched_claims_with_gold_pmid": len({(r["video"], r["claim"]) for r in recs}),
           "stages": {s: stages.get(s, 0) for s in STAGES},
           "stage_share": {s: round(stages.get(s, 0) / n, 3) if n else None for s in STAGES},
           "by_group": {}}
    for grp in sorted({r["group"] for r in recs}):
        c = Counter(r["stage"] for r in recs if r["group"] == grp)
        out["by_group"][grp] = {s: c.get(s, 0) for s in STAGES}
    never = [r for r in recs if r["stage"] == "never"]
    out["never_by_claim_query"] = dict(Counter(r["claim_worst_query"] for r in never))
    out["never_by_claim_best_query"] = dict(Counter(r["claim_best_query"] for r in never))
    if never and "live_best_rank_at_200" in never[0]:
        ranks = [r.get("live_best_rank_at_200") for r in never]
        out["never_live_rank"] = {"21-50": sum(1 for x in ranks if x and 20 < x <= 50),
                                  "1-20 (live order moved)": sum(1 for x in ranks if x and x <= 20),
                                  "51-200": sum(1 for x in ranks if x and x > 50),
                                  "not in top 200": sum(1 for x in ranks if not x)}
    out["dropped_reasons"] = dict(Counter(r.get("drop_reason") for r in recs if r["stage"] == "dropped"))
    q = [x for c in claims for x in c["queries"]]
    out["queries"] = {"verified_claims": len(claims), "queries": len(q),
                      "classes": {k: sum(1 for x in q if x["class"] == k) for k in CLASS_ORDER}}
    out["claims_by_worst_query"] = dict(Counter(c["worst"] for c in claims))
    out["claims_with_lost_referent"] = sum(1 for c in claims if c["lost_referents"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--t78-dir")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--cache", type=Path)
    args = ap.parse_args(argv)
    res = funnel(args.t78_dir)
    if args.live:
        assert args.cache, "--live needs --cache"
        res["live"] = live_depth(res, args.cache, args.t78_dir)
    res["summary"] = summarise(res)
    res["inputs"] = {"t78_ref": T78_REF, "t78_rev": subprocess.run(["git", "rev-parse", T78_REF], cwd=REPO,
                                                                     capture_output=True, text=True).stdout.strip(),
                     "split": "tune", "matcher": "T72 automatic (no manual overrides), as T80",
                     "pubmed": "live NCBI E-utilities via file cache" if args.live else "none (stored states only)"}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "funnel.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str))
    print(json.dumps(res["summary"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
