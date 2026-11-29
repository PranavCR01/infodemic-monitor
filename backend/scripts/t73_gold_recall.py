"""T73 (d): gold-cited record recall before vs after retrieval v2. No model calls, no spend.

Two claim sets, both from the golden TUNE split only (the script asserts no test row is used):

- ``gold``: every tune claim whose gold verdict is SUPPORTED or CONTRADICTED and that cites at
  least one PMID, run with the gold claim text. Grouped into ``t72`` (the 18 T72/T66 videos)
  and ``other_tune`` (tune videos T73 did not look at while building v2).
- ``t72_system``: the 26 T72 system claims (T66 stored states) that gold calls decisive and the
  system left INSUFFICIENT, run with the system claim text: T72's baseline was 3/26 with any
  gold record retrieved (in T66's own run).

Context: gold-derived only (``retrieval_recall.topic_subject``: the video topic's subject).
PubMed is queried live (NCBI E-utilities, free) through a file cache, so the configurations
see the same PubMed responses for the same query. Use ``--offline`` to run from the cache only.

    python scripts/t73_gold_recall.py --cache /tmp/t73_cache.json --out ../evals/reports/T73
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

DATASET = REPO / "research" / "claim-level" / "dataset"
T72 = REPO / "evals" / "reports" / "T72_error_analysis" / "analysis.json"
T66 = REPO / "evals" / "reports" / "T66" / "videos"


class FileCache:
    """``QueryCache`` over one JSON file (no expiry: one measurement)."""

    def __init__(self, path: Path, offline: bool = False):
        self.path, self.offline = path, offline
        self.data = json.loads(path.read_text()) if path.is_file() else {}
        self.dirty = 0

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ttl=0):
        self.data[key] = value
        self.dirty += 1
        if self.dirty >= 200:
            self.save()

    def save(self):
        if self.dirty:
            self.path.write_text(json.dumps(self.data))
            self.dirty = 0


class OfflineClient:
    request_count = 0

    def search(self, *a, **k):
        raise RuntimeError("offline: query not in cache")

    def fetch(self, *a, **k):
        raise RuntimeError("offline: record not in cache")


def tune_rows():
    videos = {}
    for r in csv.DictReader(open(DATASET / "videos.csv", encoding="utf-8")):
        if r["split"] == "tune":  # test rows are skipped unread
            videos[r["video_id"]] = r
    claims = [r for r in csv.DictReader(open(DATASET / "claims.csv", encoding="utf-8")) if r["video_id"] in videos]
    assert all(videos[c["video_id"]]["split"] == "tune" for c in claims)
    return videos, claims


def build_cases():
    from app.evaluation.retrieval_recall import ClaimCase, VideoCase, gold_pmids, topic_subject

    videos, claims = tune_rows()
    t72 = json.loads(T72.read_text())
    t72_videos = set(t72["videos"])
    assert all(videos[v]["split"] == "tune" for v in t72_videos)
    by_video: dict[str, list[dict]] = {}
    for c in claims:
        by_video.setdefault(c["video_id"], []).append(c)
    gold_cases = []
    for vid, rows in sorted(by_video.items()):
        measured = [ClaimCase(vid, c["claim_id"], c["claim_text"], c["claim_kind"],
                              gold_pmids(c["evidence_supporting"], c["evidence_contradicting"]),
                              "t72" if vid in t72_videos else "other_tune", c["claim_id"], c["claim_verdict"])
                    for c in rows if c["claim_verdict"] in ("SUPPORTED", "CONTRADICTED")]
        measured = [m for m in measured if m.gold]
        if not measured:
            continue
        ids = {m.claim_id for m in measured}
        ctx = [(c["claim_id"], c["claim_text"], c["claim_kind"]) for c in rows if c["claim_id"] not in ids]
        gold_cases.append(VideoCase(vid, topic_subject(videos[vid]["topic"]), measured, ctx))
    # T72's 26 system claims
    from app.core.graph.state import GraphClaim  # noqa: F401 - state classes load the T66 JSON

    sys_cases = []
    detail = t72["aggregate"]["matched"]["decisive_to_insufficient_detail"]
    for vid in sorted({d["video"] for d in detail}, key=lambda v: int(v[1:])):
        st = json.loads((T66 / f"{vid}.json").read_text())
        st = st.get("state", st)
        texts = {c["claim_id"]: (c["claim_text"], c.get("claim_kind") or "research_question") for c in st["claims"]}
        measured = [ClaimCase(vid, d["claim"], texts[d["claim"]][0], texts[d["claim"]][1],
                              [x.split(":", 1)[1] for x in d["gold_cited"] if x.upper().startswith("PMID:")],
                              "t72", d["gold"], d["gold_verdict"]) for d in detail if d["video"] == vid]
        ids = {m.claim_id for m in measured}
        ctx = [(cid, t, k) for cid, (t, k) in texts.items() if cid not in ids]
        sys_cases.append(VideoCase(vid, topic_subject(videos[vid]["topic"]), measured, ctx))
    return gold_cases, sys_cases


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--configs", default="v1,v1_ctx,v2,v2_ctx,v2_ctx_v1lex")
    args = ap.parse_args()

    from app.core.retrieval.pubmed import PubMedClient
    from app.core.retrieval.retriever import EvidenceRetriever
    from app.evaluation.retrieval_recall import CONFIGS, claim_result, run_video, summarize, switches

    cache = FileCache(args.cache)
    client = OfflineClient() if args.offline else PubMedClient()
    retriever = EvidenceRetriever(client, cache, max_results=20)
    gold_cases, sys_cases = build_cases()
    out: dict = {"inputs": {"pubmed": "offline cache" if args.offline else "live NCBI E-utilities (esearch/efetch)",
                            "split": "tune", "context": "gold-derived: video topic subject",
                            "n_gold_claims": sum(len(v.claims) for v in gold_cases),
                            "n_t72_system_claims": sum(len(v.claims) for v in sys_cases)},
                 "configs": {}}
    try:
        for name in args.configs.split(","):
            cfg = CONFIGS[name]
            res: dict = {}
            with switches(cfg):
                for set_name, cases in (("gold", gold_cases), ("t72_system", sys_cases)):
                    rows = []
                    for vc in cases:
                        state = run_video(vc, retriever)
                        rows += [claim_result(c, state) for c in vc.claims]
                        print(f"{name} {set_name} {vc.video_id}: "
                              f"{sum(bool(claim_result(c, state)['kept']) for c in vc.claims)}/{len(vc.claims)}",
                              flush=True)
                    res[set_name] = {"summary": summarize(rows), "claims": rows}
            out["configs"][name] = {"switches": cfg, **res}
            cache.save()
    finally:
        cache.save()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps({k: {s: v[s]["summary"] for s in ("gold", "t72_system")} for k, v in out["configs"].items()},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
