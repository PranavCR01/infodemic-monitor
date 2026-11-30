"""T85 (c, d): gold-cited record recall with the two-stage rerank (``routing.RERANK_LLM``) on T84's
retrieval v4 pools, with Europe PMC on and off, against v4's lexical rerank on the SAME pools.

Reuses T84's harness (``t84_recall.cases`` / ``CachedHaikuCaller`` / ``funnel``, T81's real
cases, T73's gold texts and nodes runner). TUNE only: ``videos.csv`` is filtered on
``split == "tune"`` before anything else is read and every video is asserted tune (T84's
``cases``, asserted again here).

Inputs it needs and never re-creates on its own:
- the PubMed / Europe PMC file cache with v4's pools (``--cache``). ``--offline`` (the default
  for every step here) refuses any search or fetch that is not in it: no new search is run;
- T84's ``search_assist`` answers (``evals/reports/T84/haiku_responses.json``), cache only.

Paid calls: the ``rerank_llm`` step only (Haiku, from ``switch_routes.RERANK_LLM`` in routing.yaml),
EVALUATION Anthropic account (``EVAL_ANTHROPIC_API_KEY``; read once, never printed or written),
through a ``SpendGuard`` booking REAL usage. Every response is cached in ``haiku_responses.json``.
Order:

1. ``--dry-run``: runs the LLM configurations with a judge that records each request and answers
   nothing (every claim falls back to the lexical result): the exact request set, its cost
   estimate (expected and worst case) and the stage-1 ceiling. No call.
2. ``--judge --live --max-usd 2``: the LLM configurations with live Haiku on cache misses.
3. ``--measure``: every configuration, model answers from the cache only (a miss is an error).

    python scripts/t85_rerank.py --dry-run --cache /path/t84_cache.json
    python scripts/t85_rerank.py --judge --live --max-usd 2.00 --cache /path/t84_cache.json
    python scripts/t85_rerank.py --measure --cache /path/t84_cache.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import threading
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

import t84_recall as t84  # noqa: E402

OUT = REPO / "evals" / "reports" / "T85"
JUDGE_CACHE = OUT / "haiku_responses.json"
LEXICAL = ("v4_ctx", "v4_ctx_pubmed_only")
LLM = ("v4_ctx_llm", "v4_ctx_pubmed_only_llm", "v4_ctx_llm_no_guard", "v4_ctx_pubmed_only_llm_no_guard")
CONFIG_NAMES = (*LEXICAL, *LLM)
EXPECTED_OUTPUT_TOKENS_PER_RECORD = 32  # one judgement object in the tool call
HARD_CAP_USD = 2.00  # the lead's cap for T85


class DryRunMiss(Exception):
    """The dry-run judge answers nothing: the claim keeps its lexical result."""


def cases():
    import t81_funnel as fn

    gold, real, stored, screen = t84.cases()
    videos, _ = fn.tune_rows()
    for vc in [*gold, *real]:
        assert videos[vc.video_id]["split"] == "tune", vc.video_id  # FIREWALL
    return gold, real, stored, screen


def routing_with_judge():
    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval import rerank_llm as rl
    from app.core.routing.config import load_routing

    route = rl.switch_route()
    assert route is not None and route.provider == "anthropic" and "haiku" in route.model, route
    return qv4.with_route(load_routing(), route, rl.STEP)


def _claim_of(body: dict) -> str:
    m = re.search(r"<claim>\n(.*?)\n</claim>", body["messages"][0]["content"], re.S)
    return m.group(1) if m else ""


class CachedJudgeCaller:
    """Router-shaped caller for ``rerank_llm`` only. ``mode``: ``cache`` (a miss raises), ``live``
    (a miss makes one guarded Haiku call) or ``dry`` (a miss is recorded and raises ``DryRunMiss``).
    Thread-safe: a claim's batches run in parallel."""

    def __init__(self, config, cache_path: Path, *, mode: str = "cache", guard=None, client=None):
        assert mode in ("cache", "live", "dry"), mode
        assert mode != "live" or (guard is not None and client is not None)
        self.config, self.path, self.mode = config, cache_path, mode
        self.cache = json.loads(cache_path.read_text()) if cache_path.is_file() else {}
        self.guard, self.client = guard, client
        self.lock = threading.Lock()
        self.live_calls = self.hits = 0
        self.requests: dict = {}  # dry: key -> (system, body)
        self.used: list[str] = []  # keys answered, in order

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.cache, indent=1, sort_keys=True, ensure_ascii=False))

    def call(self, step, body, *, system=None):
        from app.core.retrieval import rerank_llm as rl
        from app.core.routing.router import CallRecord, ModelRequest, RoutedResult

        assert step == rl.STEP, step  # no other step may be called
        route = self.config.route(step)
        key = t84.body_key(route.model, route.prompt, system or "", body)
        rec = CallRecord(step=step, provider=route.provider, model=route.model, prompt_version=route.prompt)
        with self.lock:
            hit = self.cache.get(key)
            if hit is not None:
                self.hits += 1
                self.used.append(key)
                return RoutedResult(output=hit["output"], record=rec)
            if self.mode == "dry":
                self.requests[key] = (system or "", body)
                raise DryRunMiss("dry run")
        if self.mode == "cache":
            raise RuntimeError("cache-only: no stored rerank_llm response for this request")
        self.guard.check()
        req = ModelRequest(step=step, prompt_version=route.prompt, input=body, system=system)
        t0 = time.perf_counter()
        resp = self.client.complete(route.model, req)  # GuardedClient: reserve, call, book real usage
        ms = int((time.perf_counter() - t0) * 1000)
        with self.lock:
            self.live_calls += 1
            self.used.append(key)
            self.cache[key] = {"output": resp.output, "model": route.model, "prompt": route.prompt,
                               "response_model": resp.response_model, "input_tokens": resp.input_tokens,
                               "output_tokens": resp.output_tokens, "latency_ms": ms,
                               "claim": _claim_of(body)[:120],
                               "records": body["messages"][0]["content"].count("\ntitle: ")}
            if self.live_calls % 25 == 0:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.cache, indent=1, sort_keys=True, ensure_ascii=False))
        return RoutedResult(output=resp.output, record=rec)


class OfflinePubMedClient:
    """PubMed client for ``--offline``. A search not in the cache raises (no new search is ever run).
    A PMID whose record is not cached is skipped, as a live EFetch skips a PMID it returns no
    record for (T73's ``OfflineClient`` raised there instead, which drops the whole query); each
    such PMID is counted so the report can state it."""

    request_count = 0

    def __init__(self):
        self.uncached_pmids: set[str] = set()

    def search(self, *a, **k):
        raise RuntimeError("offline: query not in cache")

    def fetch(self, pmids, *a, **k):
        self.uncached_pmids.update(pmids)
        return []


class OfflineEpmcClient:
    """Europe PMC client for ``--offline``: every search must come from the file cache."""

    request_count = 0

    def search(self, *a, **k):
        raise RuntimeError("offline: Europe PMC search not in cache")


CHUNK_BYTES = 40 * 1024 * 1024  # committed pool cache: JSON chunks, each well under GitHub's 50 MB warning


def write_chunks(cache_path: Path, out_dir: Path, chunk_bytes: int = CHUNK_BYTES) -> list[Path]:
    """Split a T73-style file cache (one JSON object) into ``pools_NNN.json`` chunks under ``out_dir``,
    keys sorted so the split is deterministic. Old chunks are removed first."""
    data = json.loads(cache_path.read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("pools_*.json"):
        old.unlink()
    paths, cur, size = [], {}, 2
    def flush():
        p = out_dir / f"pools_{len(paths):03d}.json"
        p.write_text(json.dumps(cur, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
        paths.append(p)
    for k in sorted(data):
        n = len(json.dumps({k: data[k]}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if cur and size + n > chunk_bytes:
            flush()
            cur, size = {}, 2
        cur[k] = data[k]
        size += n
    if cur:
        flush()
    return paths


def read_cache(path: Path) -> dict:
    """A file cache from one JSON file, or from a directory of ``pools_*.json`` chunks."""
    if path.is_dir():
        out: dict = {}
        for p in sorted(path.glob("pools_*.json")):
            out.update(json.loads(p.read_text()))
        return out
    return json.loads(path.read_text())


def environment(cache_path: Path, offline: bool):
    from t73_gold_recall import FileCache
    from t81_recall import CountingClient

    from app.core.retrieval.europepmc import EuropePmcClient, EuropePmcSearcher
    from app.core.retrieval.pubmed import PubMedClient
    from app.core.retrieval.retriever import EvidenceRetriever

    if not (cache_path.is_file() or (cache_path.is_dir() and any(cache_path.glob("pools_*.json")))):
        raise SystemExit(f"no pool cache at {cache_path}: T85 runs on T84's cached pools and runs no new search")
    if cache_path.is_dir():
        if not offline:
            raise SystemExit("a chunked pool cache is read-only: run offline")
        cache = FileCache(Path("/nonexistent/t85-chunked-cache.json"))
        cache.data = read_cache(cache_path)
        cache.save = lambda: None  # never written back
    else:
        cache = FileCache(cache_path)
    inner = OfflinePubMedClient() if offline else PubMedClient(api_key=os.environ.get("NCBI_API_KEY", ""))
    client = CountingClient(inner)
    retriever = EvidenceRetriever(client, cache, max_results=20)
    epmc_client = OfflineEpmcClient() if offline else EuropePmcClient()
    return {"cache": cache, "client": client, "pubmed": inner, "retriever": retriever, "epmc_client": epmc_client,
            "epmc": EuropePmcSearcher(epmc_client, retriever),
            "writer_caller": t84.CachedHaikuCaller(t84.routing_with_v4(), t84.HAIKU_CACHE)}


# ------------------------------------------------------------------ one pass


def llm_row(state, cid: str, gold) -> dict:
    """Stage-1 ceiling, stage-2 status and diversity-guard effect for one claim."""
    trail = (state.get("rerank_llm_trail") or {}).get(cid)
    if trail is None:
        return {}
    pmid = {e.evidence_id: e.pmid for e in (state.get("retrieved_evidence") or {}).get(cid, [])}
    g = set(gold)
    to_pmid = lambda ids: [pmid.get(i) or i for i in ids]  # noqa: E731
    return {"status": trail.status, "calls": trail.calls, "stage1_n": trail.stage1_n,
            "n_candidates": len(trail.candidates),
            "stage1_gold": [p for p in to_pmid(trail.candidates) if p in g],
            "lexical_kept_gold": [p for p in to_pmid(trail.lexical_kept) if p in g],
            "gold_judgements": {pmid.get(i) or i: j for i, j in trail.judgements.items() if pmid.get(i) in g},
            "diversity_fired": trail.diversity_fired, "diversity_added": to_pmid(trail.diversity_added),
            "diversity_displaced": to_pmid(trail.diversity_displaced),
            "gold_displaced": [p for p in to_pmid(trail.diversity_displaced) if p in g],
            "gold_added": [p for p in to_pmid(trail.diversity_added) if p in g]}


def llm_summary(rows) -> dict:
    with_trail = [r for r in rows if r.get("llm")]
    st: dict = {}
    for r in with_trail:
        st[r["llm"]["status"]] = st.get(r["llm"]["status"], 0) + 1
    return {
        "claims_reranked": len(with_trail), "statuses": st,
        "stage1_ceiling_claims": sum(bool(r["llm"]["stage1_gold"]) for r in with_trail),
        "stage1_ceiling_records": sum(len(r["llm"]["stage1_gold"]) for r in with_trail),
        "lexical_kept_claims": sum(bool(r["llm"]["lexical_kept_gold"]) for r in with_trail),
        "calls": sum(r["llm"]["calls"] for r in with_trail),
        "diversity_fired": sum(r["llm"]["diversity_fired"] for r in with_trail),
        "diversity_fired_claims": [f"{r['video']} {r['claim']}" for r in with_trail if r["llm"]["diversity_fired"]],
        "diversity_gold_displaced": sum(len(r["llm"]["gold_displaced"]) for r in with_trail),
        "diversity_gold_added": sum(len(r["llm"]["gold_added"]) for r in with_trail),
    }


def run_configs(gold, real, screen, env, configs, judge_caller=None, log=print) -> dict:
    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval import rerank_llm as rl
    from app.evaluation.retrieval_recall import CONFIGS, claim_result, run_video, summarize, switches

    import t81_funnel as fn

    gold_rows = {(r["video_id"], r["claim_id"]): r for rows in fn.tune_rows()[1].values() for r in rows}
    out: dict = {}
    for name in configs:
        cfg = CONFIGS[name]
        s0, f0 = env["client"].searches, env["client"].fetches
        res: dict = {}
        with switches(cfg):
            for set_name, vcs in (("real", real), ("gold", gold)):
                rows, secs = [], 0.0
                for vc in vcs:
                    judge = rl.RecordJudge(judge_caller) if cfg.get("RERANK_LLM") and judge_caller else None
                    t0 = time.perf_counter()
                    state = run_video(vc, env["retriever"], query_writer=qv4.ModelQueryWriter(env["writer_caller"]),
                                      europepmc=env["epmc"] if cfg.get("europepmc", True) else None,
                                      record_judge=judge)
                    dt = time.perf_counter() - t0
                    secs += dt
                    for c in vc.claims:
                        row = claim_result(c, state)
                        row.pop("v4", None), row.pop("queries", None)  # T84 published these
                        row["llm"] = llm_row(state, c.claim_id, c.gold)
                        row["errors"] = [e.message[:160] for e in state.get("errors", [])
                                         if getattr(e, "claim_id", None) == c.claim_id]
                        row["screen_only"] = (screen[(vc.video_id, c.claim_id)] if set_name == "real" else
                                              gold_rows[(vc.video_id, c.claim_id)].get("claim_source") == "screen")
                        rows.append(row)
                    log(f"{name} {set_name} {vc.video_id}: {sum(bool(r['kept']) for r in rows[-len(vc.claims):])}"
                        f"/{len(vc.claims)} {dt:.1f}s")
                head = [r for r in rows if not r["screen_only"]]
                summ = summarize(head)
                summ["funnel"] = {g: t84.funnel([r for r in head if g == "all" or r["group"] == g])
                                  for g in ("all", "t72", "other_tune")}
                summ["llm"] = {g: llm_summary([r for r in head if g == "all" or r["group"] == g])
                               for g in ("all", "t72", "other_tune")}
                summ["screen_only"] = [f"{r['video']} {r['claim']}" for r in rows if r["screen_only"]]
                summ["screen_only_summary"] = summarize([r for r in rows if r["screen_only"]])["all"] \
                    if summ["screen_only"] else None
                summ["screen_only_llm"] = llm_summary([r for r in rows if r["screen_only"]])
                summ["wall_seconds"] = round(secs, 1)
                res[set_name] = {"summary": summ, "claims": rows}
        out[name] = {"switches": cfg, "new_esearch_sent": env["client"].searches - s0,
                     "new_efetch_sent": env["client"].fetches - f0, **res}
    return out


# ------------------------------------------------------------------ steps


def dry_run(gold, real, screen, env) -> dict:
    from app.core.retrieval import rerank_llm as rl
    from app.evaluation.routing_experiment.cost import estimate_input_tokens, price_usd

    cfg = routing_with_judge()
    route = cfg.route(rl.STEP)
    price = cfg.price(route.model)
    caller = CachedJudgeCaller(cfg, JUDGE_CACHE, mode="dry")
    passes = run_configs(gold, real, screen, env, [c for c in LLM if "no_guard" not in c], caller, log=lambda *_: None)
    toks, recs = [], []
    for system, body in caller.requests.values():
        toks.append(estimate_input_tokens(system, body))
        recs.append(body["messages"][0]["content"].count("\ntitle: "))
    n = len(toks)
    exp = price_usd(price, sum(toks), EXPECTED_OUTPUT_TOKENS_PER_RECORD * sum(recs))
    worst = price_usd(price, sum(toks) * 1.25, rl.MAX_OUTPUT_TOKENS * n)
    claims = sum(p[s]["summary"]["llm"]["all"]["claims_reranked"] + len(p[s]["summary"]["screen_only"])
                 for p in passes.values() for s in ("real", "gold"))
    ceiling = {name: {s: {k: p[s]["summary"]["llm"]["all"][k] for k in
                          ("claims_reranked", "stage1_ceiling_claims", "stage1_ceiling_records", "lexical_kept_claims")}
                      | {"claims": p[s]["summary"]["all"]["claims"],
                         "any_gold_retrieved": p[s]["summary"]["all"]["any_gold_retrieved"],
                         # every claim falls back in a dry run: this is the lexical result, offline
                         "final_kept_claims_lexical_fallback": p[s]["summary"]["all"]["any_gold_kept"],
                         "funnel": p[s]["summary"]["funnel"]["all"]}
                      for s in ("real", "gold")} for name, p in passes.items()}
    return {"model": route.model, "prompt": route.prompt, "price_per_mtok": price.model_dump(),
            "stage1_n": rl.STAGE1_N, "batch_size": rl.BATCH_SIZE, "calls_not_cached": n,
            "calls_cached": caller.hits, "records_judged": sum(recs), "claim_reranks": claims,
            "mean_input_tokens_est": round(sum(toks) / max(1, n)),
            "expected_output_tokens_per_record": EXPECTED_OUTPUT_TOKENS_PER_RECORD,
            "max_output_tokens_per_call": rl.MAX_OUTPUT_TOKENS,
            "expected_usd": round(exp or 0, 4), "worst_case_usd": round(worst or 0, 4),
            "expected_usd_per_claim": round((exp or 0) / max(1, claims), 5), "stage1_ceiling": ceiling,
            "pmids_without_cached_record": len(getattr(env["pubmed"], "uncached_pmids", set()))}


def judge_live(gold, real, screen, env, max_usd: float) -> dict:
    from app.core.routing.clients import AnthropicModelClient
    from app.evaluation.routing_experiment.cost import SpendGuard

    cfg = routing_with_judge()
    guard = SpendGuard(cap_usd=float(max_usd), pricing=dict(cfg.pricing))
    key = os.environ.get("EVAL_ANTHROPIC_API_KEY", "")
    if not key:
        raise SystemExit("EVAL_ANTHROPIC_API_KEY is not set; refusing to fall back to another account")
    client = guard.wrap(AnthropicModelClient(api_key=key))
    del key
    caller = CachedJudgeCaller(cfg, JUDGE_CACHE, mode="live", guard=guard, client=client)
    try:
        run_configs(gold, real, screen, env, [c for c in LLM if "no_guard" not in c], caller,
                    log=lambda m: print(f"{m} live={caller.live_calls} spent=${guard.spent_usd:.4f}", flush=True))
    finally:
        caller.save()
    return {"guard": guard.summary(), "live_calls": caller.live_calls, "cache_hits": caller.hits,
            "stopped": "spend cap" if guard.exhausted else None}


def latency_and_cost(passes: dict) -> dict:
    """Per call and per claim, from the cached responses (real latency and usage of the live run)."""
    from app.core.retrieval import rerank_llm as rl

    cfg = routing_with_judge()
    price = cfg.price(cfg.route(rl.STEP).model)
    cache = json.loads(JUDGE_CACHE.read_text()) if JUDGE_CACHE.is_file() else {}
    lat = sorted(v["latency_ms"] for v in cache.values() if v.get("latency_ms") is not None)
    q = lambda p: lat[min(len(lat) - 1, int(p * len(lat)))] if lat else None  # noqa: E731
    by_claim: dict = {}
    for v in cache.values():
        by_claim.setdefault(v.get("claim", ""), []).append(v)
    usd = [sum(t84_price(price, x) for x in vs) for vs in by_claim.values()]
    wall = [max(x["latency_ms"] for x in vs) * math.ceil(len(vs) / rl.BATCH_WORKERS) for vs in by_claim.values()]
    return {"calls": len(cache), "latency_ms_p50": q(0.5), "latency_ms_p90": q(0.9),
            "input_tokens_mean": round(sum(v["input_tokens"] or 0 for v in cache.values()) / max(1, len(cache))),
            "output_tokens_mean": round(sum(v["output_tokens"] or 0 for v in cache.values()) / max(1, len(cache))),
            "usd_per_claim_mean": round(sum(usd) / max(1, len(usd)), 5),
            "claim_wall_ms_est_p50": sorted(wall)[len(wall) // 2] if wall else None,
            "note": "claim wall = slowest batch x ceil(batches / BATCH_WORKERS): a claim's batches run in parallel"}


def t84_price(price, v) -> float:
    from app.evaluation.routing_experiment.cost import price_usd

    return price_usd(price, v.get("input_tokens") or 0, v.get("output_tokens") or 0) or 0.0


def measure(gold, real, screen, env, out_dir: Path, configs) -> dict:
    cfg = routing_with_judge()
    caller = CachedJudgeCaller(cfg, JUDGE_CACHE, mode="cache")
    passes = run_configs(gold, real, screen, env, configs, caller)
    out = {"inputs": {"pools": "T84 v4 pools from the PubMed / Europe PMC file cache (offline: no new search)",
                      "search_assist": "T84 cached Haiku answers (evals/reports/T84/haiku_responses.json)",
                      "rerank_llm": "cached Haiku answers (evals/reports/T85/haiku_responses.json)",
                      "split": "tune", "measured_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())},
           "configs": passes, "latency_and_cost": latency_and_cost(passes),
           "pmids_without_cached_record": sorted(getattr(env["pubmed"], "uncached_pmids", set()))}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "recall.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    print(json.dumps({k: {s: {x: v[s]["summary"][x] for x in ("all", "funnel")} | {"llm": v[s]["summary"]["llm"]["all"]}
                          for s in ("real", "gold")} for k, v in passes.items()}, indent=1, default=str))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--max-usd", type=float)
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--cache", type=Path, required=True, help="T84's PubMed / Europe PMC file cache")
    ap.add_argument("--allow-new-searches", action="store_true",
                    help="NOT for T85 as approved: lets cache misses reach NCBI / Europe PMC")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--configs", default=",".join(CONFIG_NAMES))
    ap.add_argument("--write-chunks", type=Path, help="split --cache into pools_NNN.json chunks in this directory")
    args = ap.parse_args(argv)
    if args.write_chunks:
        print([str(p) for p in write_chunks(args.cache, args.write_chunks)])
        return 0
    gold, real, _stored, screen = cases()
    env = environment(args.cache, offline=not args.allow_new_searches)
    if args.dry_run or args.judge:
        est = dry_run(gold, real, screen, env)
        args.out.mkdir(parents=True, exist_ok=True)
        print(json.dumps(est, indent=1))
        spend = {"dry_run": est}
        if args.judge:
            if not args.live or args.max_usd is None or not (0 < args.max_usd <= HARD_CAP_USD):
                raise SystemExit(f"paid calls need --live and --max-usd in (0, {HARD_CAP_USD:.2f}] (lead's hard cap)")
            if est["worst_case_usd"] > args.max_usd:
                raise SystemExit(f"worst-case estimate ${est['worst_case_usd']} exceeds the cap; cut the claim set")
            spend["live"] = judge_live(gold, real, screen, env, args.max_usd)
            print(json.dumps(spend["live"], indent=1))
        (args.out / "spend.json").write_text(json.dumps(spend, indent=1))
    if args.measure:
        measure(gold, real, screen, env, args.out, args.configs.split(","))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
