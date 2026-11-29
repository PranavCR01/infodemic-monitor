"""T81 (c): gold-cited record recall, retrieval v2 vs v3, on two inputs. No model calls.

T73's harness (``app.evaluation.retrieval_recall``): the graph's own ``plan_retrieval`` ->
``retrieve_evidence`` -> ``rerank_evidence`` round after round, live PubMed (NCBI E-utilities,
free) through one file cache, so every configuration sees the same response for the same query.

Inputs, TUNE only (videos.csv is filtered on ``split == "tune"`` first; asserted per video):

- ``gold``: T73's gold set: tune claims with a SUPPORTED / CONTRADICTED gold verdict and a cited
  PMID, gold claim text, gold-derived context (topic subject, scope specific), as T73 ran it.
- ``real``: T78's real-model claims (``origin/eval/T78`` states, read with ``git show``): every
  verified claim T72's automatic matcher maps to a gold claim citing a PMID (T80's 33), with
  T78's own claim text, claim kind, T70 contexts (their real scope) and video topic. The video's
  other claims are context (not searched), as in the run.

Groups: ``t66`` (T66's 18 videos, = T72's) and ``other_tune``. Configurations:
``v2_ctx`` (T78's retrieval: RETRIEVAL_V2 + CLAIM_CONTEXT), ``v3_ctx`` (v3 as built), and
``v3_ctx_depth50`` (v3 with Tier 1 fetched 50 deep: measured, not adopted). Request volume: esearch calls per claim are the queries in its
trail; NCBI requests actually sent are counted per configuration (cache misses only).

    python scripts/t81_recall.py --cache /tmp/t81_cache.json --out ../evals/reports/T81
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

CONFIG_NAMES = ("v2_ctx", "v3_ctx", "v3_ctx_depth50")


def real_cases():
    """T78's matched verified claims with a gold PMID, as VideoCases with real context."""
    import t81_funnel as fn
    from pydantic import TypeAdapter

    from app.core.graph.state import PipelineState
    from app.evaluation.retrieval_recall import ClaimCase, VideoCase, gold_pmids

    t72 = fn._load("t72", REPO / "evals" / "reports" / "T72_error_analysis" / "analyze_t72.py")
    ta = TypeAdapter(PipelineState)
    videos, gold = fn.tune_rows()
    t66 = fn.t66_videos()
    cases, stored, screen = [], {}, {}
    for vid in fn.t78_video_ids():
        assert videos[vid]["split"] == "tune", vid
        st = ta.validate_python(fn.load_t78(vid)["state"])
        by_id = {g["claim_id"]: g for g in gold.get(vid, [])}
        matches = t72.match_video(vid, list(st.get("claims") or []), gold.get(vid, []), False)
        measured = []
        for c in st.get("claims") or []:
            if c.claim_id not in (st.get("verification_results") or {}):
                continue
            gid = (matches.get(c.claim_id) or {}).get("gold")
            if not gid:
                continue
            g = by_id[gid]
            pm = gold_pmids(g["evidence_supporting"], g["evidence_contradicting"])
            if not pm:
                continue
            screen[(vid, c.claim_id)] = fn.screen_only(c.source_segment_ids, g)
            measured.append(ClaimCase(vid, c.claim_id, c.claim_text, c.claim_kind or "research_question", pm,
                                      "t72" if vid in t66 else "other_tune", gid, g["claim_verdict"]))
            stored[(vid, c.claim_id)] = [q.query for rnd in (st.get("retrieval_v2_trail") or {}).get(c.claim_id, [])
                                         for q in rnd.queries]
        if not measured:
            continue
        ids = {m.claim_id for m in measured}
        ctx = [(c.claim_id, c.claim_text, c.claim_kind or "research_question") for c in st["claims"]
               if c.claim_id not in ids]
        cases.append(VideoCase(vid, "", measured, ctx, contexts=dict(st.get("claim_contexts") or {}),
                               topic=st.get("video_topic")))
    return cases, stored, screen


class CountingClient:
    """The PubMed client, counting esearch / efetch requests actually sent (cache misses)."""

    def __init__(self, inner):
        self.inner = inner
        self.searches = self.fetches = 0

    @property
    def request_count(self):
        return self.inner.request_count

    def search(self, *a, **k):
        self.searches += 1
        return self.inner.search(*a, **k)

    def fetch(self, *a, **k):
        self.fetches += 1
        return self.inner.fetch(*a, **k)


def fn_gold() -> dict:
    import t81_funnel as fn

    return fn.tune_rows()[1]


def per_claim_requests(state, cid: str) -> dict:
    qs = [q for rnd in (state.get("retrieval_v2_trail") or {}).get(cid, []) for q in rnd.queries]
    tiers = (state.get("evidence_tiers") or {}).get(cid)
    return {"esearch": len(qs), "efetch_max": sum(1 for q in qs if (q.records or 0) > 0)
            + (1 if tiers is not None and tiers.abstracts_filled else 0)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--configs", default=",".join(CONFIG_NAMES))
    args = ap.parse_args(argv)

    from t73_gold_recall import FileCache, OfflineClient, build_cases

    from app.core.retrieval.pubmed import PubMedClient
    from app.core.retrieval.retriever import EvidenceRetriever
    from app.evaluation.retrieval_recall import CONFIGS, claim_result, run_video, summarize, switches

    cache = FileCache(args.cache)
    inner = OfflineClient() if args.offline else PubMedClient(api_key=os.environ.get("NCBI_API_KEY", ""))
    client = CountingClient(inner)
    retriever = EvidenceRetriever(client, cache, max_results=20)
    gold_cases, _ = build_cases()
    real, stored, screen = real_cases()
    gold_rows = {(r["video_id"], r["claim_id"]): r for rows in fn_gold().values() for r in rows}
    out: dict = {"inputs": {"pubmed": "offline cache" if args.offline else "live NCBI E-utilities (esearch/efetch)",
                            "ncbi_api_key": bool(os.environ.get("NCBI_API_KEY")), "split": "tune",
                            "gold": "T73 gold set: gold claim text, gold-derived context (topic subject, specific)",
                            "real": "T78 matched verified claims: T78 claim text, T70 contexts (real scope), topic",
                            "n_gold_claims": sum(len(v.claims) for v in gold_cases),
                            "n_real_claims": sum(len(v.claims) for v in real)},
                 "configs": {}}
    try:
        for name in args.configs.split(","):
            cfg = CONFIGS[name]
            s0, f0 = client.searches, client.fetches
            res: dict = {}
            with switches(cfg):
                for set_name, cases in (("gold", gold_cases), ("real", real)):
                    rows = []
                    for vc in cases:
                        state = run_video(vc, retriever)
                        for c in vc.claims:
                            row = claim_result(c, state)
                            row["requests"] = per_claim_requests(state, c.claim_id)
                            row["screen_only"] = (screen[(vc.video_id, c.claim_id)] if set_name == "real" else
                                                  gold_rows[(vc.video_id, c.claim_id)].get("claim_source") == "screen")
                            if set_name == "real" and name == "v2_ctx":
                                row["reproduces_t78_queries"] = row["queries"] == stored[(vc.video_id, c.claim_id)]
                            rows.append(row)
                        print(f"{name} {set_name} {vc.video_id}: "
                              f"{sum(bool(r['kept']) for r in rows[-len(vc.claims):])}/{len(vc.claims)}", flush=True)
                    # Headline excludes screen-only claims (lead 2026-11-29: OCR is not used).
                    summ = summarize([r for r in rows if not r["screen_only"]])
                    summ["screen_only"] = [f"{r['video']} {r['claim']}" for r in rows if r["screen_only"]]
                    summ["all_including_screen_only"] = summarize(rows)["all"]
                    summ["esearch_per_claim"] = round(sum(r["requests"]["esearch"] for r in rows) / max(1, len(rows)), 2)
                    summ["efetch_max_per_claim"] = round(
                        sum(r["requests"]["efetch_max"] for r in rows) / max(1, len(rows)), 2)
                    res[set_name] = {"summary": summ, "claims": rows}
            out["configs"][name] = {"switches": cfg, "live_esearch_sent": client.searches - s0,
                                    "live_efetch_sent": client.fetches - f0, **res}
            cache.save()
    finally:
        cache.save()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "recall.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    print(json.dumps({k: {s: v[s]["summary"] for s in ("gold", "real")} for k, v in out["configs"].items()},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
