"""T84 (d): gold-cited record recall with retrieval v4 (model-written searches, Europe PMC, 40-deep
pools), against T78 (v2) and T81 (v3), on T78's REAL extracted claims and on T73's gold texts.

Reuses T81's harness (``t81_recall.real_cases``, ``t73_gold_recall.build_cases``, T73's
``retrieval_recall`` nodes runner) with live PubMed (NCBI E-utilities) and Europe PMC through one
file cache, so every configuration sees the same responses. TUNE only: ``videos.csv`` is filtered on
``split == "tune"`` before anything else is read (``t81_funnel.tune_rows``) and every video is
asserted tune here again.

Paid calls: the ``search_assist`` step only (Haiku, from ``switch_routes.RETRIEVAL_V4`` in
routing.yaml), one call per distinct (claim, context, topic), EVALUATION Anthropic account
(``EVAL_ANTHROPIC_API_KEY``; the key is read once and never printed or written). Order:

1. ``--dry-run``: the cost estimate (calls x estimated input tokens x Haiku prices from
   routing.yaml, expected and worst case); no call, no network.
2. ``--write-queries --live --max-usd 2``: every writer call not already in the response cache
   (``--haiku-cache``), through a ``SpendGuard`` booking REAL usage, stopping at the cap.
3. ``--recall``: every configuration, writer answers from the cache only (a miss is an error),
   PubMed / Europe PMC live through ``--cache``.

    python scripts/t84_recall.py --dry-run
    python scripts/t84_recall.py --write-queries --live --max-usd 2.00
    python scripts/t84_recall.py --recall --cache /tmp/t84_cache.json --out ../evals/reports/T84
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

OUT = REPO / "evals" / "reports" / "T84"
HAIKU_CACHE = OUT / "haiku_responses.json"
CONFIG_NAMES = ("v2_ctx", "v3_ctx", "v4_ctx", "v4_ctx_pubmed_only", "v4_ctx_no_term_rerank", "v4_ctx_depth20")
ADOPTED = "v4_ctx"
EXPECTED_OUTPUT_TOKENS = 550  # a 4-search tool call; the worst case is the cap (1200)


# ------------------------------------------------------------------ inputs


def cases():
    """(gold_cases, real_cases, stored T78 queries, screen-only map), tune only."""
    import t81_funnel as fn
    from t73_gold_recall import build_cases
    from t81_recall import real_cases

    videos, _ = fn.tune_rows()
    gold, _ = build_cases()
    real, stored, screen = real_cases()
    for vc in [*gold, *real]:
        assert videos[vc.video_id]["split"] == "tune", vc.video_id  # FIREWALL
    return gold, real, stored, screen


def writer_inputs(vc, claim_id: str) -> tuple[tuple, object]:
    """What ``retrieval_nodes.plan_v4`` sends the writer for this claim, with CLAIM_CONTEXT on
    (as every measured configuration runs): the same context and topic the nodes read."""
    from app.core.retrieval import query_v4 as qv4
    from app.evaluation.retrieval_recall import gold_context

    if vc.contexts is not None:
        raw = vc.contexts.get(claim_id)
    else:
        raw = gold_context(claim_id, vc.subject)
    return qv4.model_context(raw), qv4.model_topic(vc.topic)


def all_requests(gold, real):
    """Every distinct writer request: key -> (claim_text, context, topic, [(set, video, claim)])."""
    from app.core.retrieval import query_v4 as qv4

    out: dict = {}
    for set_name, vcs in (("real", real), ("gold", gold)):
        for vc in vcs:
            for c in vc.claims:
                ctx, topic = writer_inputs(vc, c.claim_id)
                k = qv4.writer_key(c.text, ctx, topic)
                out.setdefault(k, [c.text, ctx, topic, []])[3].append((set_name, vc.video_id, c.claim_id))
    return out


# ------------------------------------------------------------------ Haiku caller


def routing_with_v4():
    from app.core.retrieval import query_v4 as qv4
    from app.core.routing.config import load_routing

    route = qv4.switch_route()
    assert route is not None and route.provider == "anthropic" and "haiku" in route.model, route
    return qv4.with_route(load_routing(), route)


def body_key(model: str, prompt: str, system: str, body: dict) -> str:
    return hashlib.sha256(json.dumps([model, prompt, system, body], sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()


class CachedHaikuCaller:
    """Router-shaped caller for ``search_assist`` only: answers from the response cache; on a
    miss, makes one guarded Haiku call (``live``) or raises (cache-only). No fallback model."""

    def __init__(self, config, cache_path: Path, *, guard=None, client=None):
        self.config = config
        self.path = cache_path
        self.cache = json.loads(cache_path.read_text()) if cache_path.is_file() else {}
        self.guard, self.client = guard, client
        self.live_calls = 0
        self.hits = 0

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.cache, indent=1, sort_keys=True, ensure_ascii=False))

    def call(self, step, body, *, system=None):
        from app.core.retrieval.query_v4 import SEARCH_ASSIST_STEP
        from app.core.routing.router import ModelRequest, RoutedResult, CallRecord

        assert step == SEARCH_ASSIST_STEP, step  # no other step may be called
        route = self.config.route(step)
        key = body_key(route.model, route.prompt, system or "", body)
        hit = self.cache.get(key)
        rec = CallRecord(step=step, provider=route.provider, model=route.model, prompt_version=route.prompt)
        if hit is not None:
            self.hits += 1
            return RoutedResult(output=hit["output"], record=rec)
        if self.client is None:
            raise RuntimeError("cache-only: no stored search_assist response for this request")
        self.guard.check()
        req = ModelRequest(step=step, prompt_version=route.prompt, input=body, system=system)
        t0 = time.perf_counter()
        resp = self.client.complete(route.model, req)  # GuardedClient: reserve, call, book real usage
        ms = int((time.perf_counter() - t0) * 1000)
        self.live_calls += 1
        self.cache[key] = {"output": resp.output, "model": route.model, "prompt": route.prompt,
                           "response_model": resp.response_model, "input_tokens": resp.input_tokens,
                           "output_tokens": resp.output_tokens, "latency_ms": ms,
                           "claim": body["messages"][0]["content"][:120]}
        self.save()
        return RoutedResult(output=resp.output, record=rec)


def dry_run(gold, real) -> dict:
    from app.core.graph.stance import load_prompt
    from app.core.retrieval import query_v4 as qv4
    from app.evaluation.routing_experiment.cost import estimate_input_tokens, price_usd

    cfg = routing_with_v4()
    route = cfg.route(qv4.SEARCH_ASSIST_STEP)
    price = cfg.price(route.model)
    system = load_prompt(route.prompt)
    reqs = all_requests(gold, real)
    cached = json.loads(HAIKU_CACHE.read_text()) if HAIKU_CACHE.is_file() else {}
    toks, n_new = [], 0
    for text, ctx, topic, _ in reqs.values():
        body = qv4.request_body(text, ctx, topic)
        toks.append(estimate_input_tokens(system, body))
        n_new += body_key(route.model, route.prompt, system, body) not in cached
    n = len(toks)
    mean_in = sum(toks) / max(1, n)
    exp = price_usd(price, sum(toks), EXPECTED_OUTPUT_TOKENS * n)
    worst = price_usd(price, sum(toks) * 1.25, qv4.MAX_OUTPUT_TOKENS * n)
    by_set = {s: sum(1 for v in reqs.values() if any(x[0] == s for x in v[3])) for s in ("real", "gold")}
    return {"model": route.model, "prompt": route.prompt, "price_per_mtok": price.model_dump(),
            "calls": n, "calls_not_cached": n_new, "calls_by_input": by_set,
            "queries_per_call": f"{qv4.MIN_QUERIES}-{qv4.MAX_QUERIES} (one call writes all of a claim's searches)",
            "mean_input_tokens_est": round(mean_in), "expected_output_tokens": EXPECTED_OUTPUT_TOKENS,
            "max_output_tokens": qv4.MAX_OUTPUT_TOKENS, "expected_usd": round(exp, 4), "worst_case_usd": round(worst, 4)}


def write_queries(gold, real, max_usd: float) -> dict:
    from app.core.retrieval import query_v4 as qv4
    from app.core.routing.clients import AnthropicModelClient
    from app.evaluation.routing_experiment.cost import SpendGuard

    cfg = routing_with_v4()
    guard = SpendGuard(cap_usd=float(max_usd), pricing=dict(cfg.pricing))
    key = os.environ.get("EVAL_ANTHROPIC_API_KEY", "")
    if not key:
        raise SystemExit("EVAL_ANTHROPIC_API_KEY is not set; refusing to fall back to another account")
    client = guard.wrap(AnthropicModelClient(api_key=key))
    del key
    caller = CachedHaikuCaller(cfg, HAIKU_CACHE, guard=guard, client=client)
    writer = qv4.ModelQueryWriter(caller)
    statuses: dict = {}
    stopped = None
    for k, (text, ctx, topic, refs) in all_requests(gold, real).items():
        if guard.exhausted:
            stopped = f"spend cap reached before {refs[0]}"
            break
        res = writer(text, ctx, topic)
        statuses[res.status] = statuses.get(res.status, 0) + 1
        if res.status.startswith("error:SpendCap"):
            stopped = f"spend cap at {refs[0]}"
            break
        print(f"{refs[0]} {res.status} live={caller.live_calls} spent=${guard.spent_usd:.4f}", flush=True)
    caller.save()
    return {"guard": guard.summary(), "live_calls": caller.live_calls, "cache_hits": caller.hits,
            "statuses": statuses, "stopped": stopped}


# ------------------------------------------------------------------ recall


def kept_but_insufficient(real) -> list[dict]:
    """T78 claims (stored states) with a gold-cited PMID among the records the verifier got and
    an INSUFFICIENT_EVIDENCE verdict. Listed, not fixed (verifier strictness, a later task)."""
    import t81_funnel as fn
    from pydantic import TypeAdapter

    from app.core.graph.state import PipelineState

    ta = TypeAdapter(PipelineState)
    out = []
    for vc in real:
        st = ta.validate_python(fn.load_t78(vc.video_id)["state"])
        for c in vc.claims:
            kept = {e.pmid for e in (st.get("reranked_evidence") or {}).get(c.claim_id, []) if e.pmid}
            v = (st.get("verification_results") or {}).get(c.claim_id)
            verdict = getattr(getattr(v, "verdict", None), "value", None) or str(getattr(v, "verdict", ""))
            gk = [p for p in c.gold if p in kept]
            if gk:
                out.append({"video": vc.video_id, "claim": c.claim_id, "gold_kept": gk, "verdict": verdict,
                            "gold_verdict": c.verdict, "insufficient": verdict == "INSUFFICIENT_EVIDENCE",
                            "text": c.text[:100]})
    return out


def funnel(rows) -> dict:
    """Stage of every gold-cited record (no verifier runs here, so no 'cited' stage)."""
    st = {"never": 0, "dropped": 0, "kept": 0}
    for r in rows:
        for p in r["gold"]:
            st["kept" if p in r["kept"] else "dropped" if p in r["retrieved"] else "never"] += 1
    return st


def recall(gold, real, stored, screen, cache_path: Path, out_dir: Path, configs, offline: bool) -> dict:
    from t73_gold_recall import FileCache, OfflineClient
    from t81_recall import CountingClient, per_claim_requests

    import t81_funnel as fn
    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval.europepmc import EuropePmcClient, EuropePmcSearcher
    from app.core.retrieval.pubmed import PubMedClient
    from app.core.retrieval.retriever import EvidenceRetriever
    from app.evaluation.retrieval_recall import CONFIGS, claim_result, run_video, summarize, switches

    class BigFileCache(FileCache):
        """T73's file cache, rewritten every 5000 entries instead of 200: the file passes 20 MB
        with 40-deep pools, and rewriting it was a large share of the harness's wall time."""

        def set(self, key, value, ttl=0):
            self.data[key] = value
            self.dirty += 1
            if self.dirty >= 5000:
                self.save()

    cache = BigFileCache(cache_path)
    inner = OfflineClient() if offline else PubMedClient(api_key=os.environ.get("NCBI_API_KEY", ""))
    client = CountingClient(inner)
    retriever = EvidenceRetriever(client, cache, max_results=20)
    epmc_client = EuropePmcClient()
    epmc = EuropePmcSearcher(epmc_client, retriever)
    caller = CachedHaikuCaller(routing_with_v4(), HAIKU_CACHE)  # cache only: no paid call here
    gold_rows = {(r["video_id"], r["claim_id"]): r for rows in fn.tune_rows()[1].values() for r in rows}
    out: dict = {"inputs": {
        "pubmed": "offline cache" if offline else "live NCBI E-utilities (esearch/efetch) through a file cache",
        "europepmc": "live Europe PMC REST search (resultType=lite, SRC:MED) through the same cache; records by EFetch",
        "haiku": "search_assist responses from the response cache (haiku_responses.json); no paid call in this step",
        "ncbi_api_key": bool(os.environ.get("NCBI_API_KEY")), "split": "tune", "v4_depth": qv4.V4_DEPTH,
        "n_gold_claims": sum(len(v.claims) for v in gold), "n_real_claims": sum(len(v.claims) for v in real),
        "measured_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}, "configs": {}}
    try:
        for name in configs:
            cfg = CONFIGS[name]
            s0, f0, e0 = client.searches, client.fetches, epmc_client.request_count
            res: dict = {}
            with switches(cfg):
                v4 = bool(cfg.get("RETRIEVAL_V4"))
                for set_name, vcs in (("real", real), ("gold", gold)):
                    rows, secs = [], 0.0
                    for vc in vcs:
                        writer = qv4.ModelQueryWriter(caller) if v4 else None
                        t0 = time.perf_counter()
                        state = run_video(vc, retriever, query_writer=writer,
                                          europepmc=epmc if v4 and cfg.get("europepmc", True) else None)
                        dt = time.perf_counter() - t0
                        secs += dt
                        for c in vc.claims:
                            row = claim_result(c, state)
                            row["requests"] = per_claim_requests(state, c.claim_id)
                            trail = [q for rnd in (state.get("retrieval_v2_trail") or {}).get(c.claim_id, [])
                                     for q in rnd.queries]
                            row["requests"]["epmc_search"] = sum(1 for q in trail if qv4.is_epmc(q.kind))
                            row["requests"]["epmc_duplicates_dropped"] = sum(
                                (q.hits or 0) - (q.records or 0) for q in trail if qv4.is_epmc(q.kind))
                            row["kept_from"] = kept_sources(state, c.claim_id, c.gold)
                            row["errors"] = [e.message[:160] for e in state.get("errors", [])
                                             if getattr(e, "claim_id", None) == c.claim_id]
                            row["video_seconds"] = round(dt, 2)
                            row["screen_only"] = (screen[(vc.video_id, c.claim_id)] if set_name == "real" else
                                                  gold_rows[(vc.video_id, c.claim_id)].get("claim_source") == "screen")
                            if set_name == "real" and name == "v2_ctx":
                                row["reproduces_t78_queries"] = row["queries"] == stored[(vc.video_id, c.claim_id)]
                            rows.append(row)
                        print(f"{name} {set_name} {vc.video_id}: {sum(bool(r['kept']) for r in rows[-len(vc.claims):])}"
                              f"/{len(vc.claims)} {dt:.1f}s", flush=True)
                    head = [r for r in rows if not r["screen_only"]]
                    summ = summarize(head)
                    summ["funnel"] = {g: funnel([r for r in head if g == "all" or r["group"] == g])
                                      for g in ("all", "t72", "other_tune")}
                    summ["screen_only"] = [f"{r['video']} {r['claim']}" for r in rows if r["screen_only"]]
                    summ["screen_only_summary"] = summarize([r for r in rows if r["screen_only"]])["all"] \
                        if summ["screen_only"] else None
                    summ["all_including_screen_only"] = summarize(rows)["all"]
                    summ["v4_status"] = {}
                    for r in rows:
                        st4 = (r.get("v4") or {}).get("status")
                        if st4:
                            summ["v4_status"][st4] = summ["v4_status"].get(st4, 0) + 1
                    summ["wall_seconds"] = round(secs, 1)
                    summ["seconds_per_claim"] = round(secs / max(1, len(rows)), 2)
                    for k in ("esearch", "efetch_max", "epmc_search"):
                        summ[f"{k}_per_claim"] = round(sum(r["requests"][k] for r in rows) / max(1, len(rows)), 2)
                    res[set_name] = {"summary": summ, "claims": rows}
            out["configs"][name] = {"switches": cfg, "live_esearch_sent": client.searches - s0,
                                    "live_efetch_sent": client.fetches - f0,
                                    "live_epmc_sent": epmc_client.request_count - e0, **res}
            cache.save()
            out_dir.mkdir(parents=True, exist_ok=True)  # written after every configuration
            (out_dir / "recall.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    finally:
        cache.save()
    out["kept_but_insufficient_t78"] = kept_but_insufficient(real)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "recall.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    print(json.dumps({k: {s: {x: v[s]["summary"][x] for x in ("all", "funnel")} for s in ("real", "gold")}
                      for k, v in out["configs"].items()}, indent=1))
    return out


def prefetch_epmc(gold, real, cache_path: Path, workers: int = 4, depths=(40, 20)) -> dict:
    """Run every Europe PMC search the v4 configurations will send, ``workers`` at a time, into
    the file cache (written from this thread only). Europe PMC answers take 1-30 s each, so the
    sequential harness spent most of its time waiting on them; the node itself runs them one
    after another, and the latency reported is the sequential first run's."""
    from concurrent.futures import ThreadPoolExecutor

    from t73_gold_recall import FileCache

    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval.europepmc import EuropePmcClient, epmc_search_key

    caller = CachedHaikuCaller(routing_with_v4(), HAIKU_CACHE)
    writer = qv4.ModelQueryWriter(caller)
    todo: list[tuple[str, int]] = []
    for text, ctx, topic, _ in all_requests(gold, real).values():
        res = writer(text, ctx, topic)
        built, _ = qv4.build_queries(res.output) if res.output is not None else ((), ())
        for b in built:
            for d in depths:
                todo.append((b.epmc, d))
    cache = FileCache(cache_path)
    todo = [x for x in dict.fromkeys(todo) if cache.get(epmc_search_key(*x)) is None]
    client = EuropePmcClient()  # one client: its lock spaces request starts at 3/s across threads

    def one(x):
        q, d = x
        try:
            n, hits = client.search(q, d)
            return x, {"n": n, "hits": [h.__dict__ for h in hits]}, None
        except Exception as exc:  # noqa: BLE001 - left uncached; the run retries it
            return x, None, type(exc).__name__

    errors: dict = {}
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, (x, val, err) in enumerate(pool.map(one, todo)):
            if val is not None:
                cache.data[epmc_search_key(*x)] = val
                cache.dirty += 1
            else:
                errors[err] = errors.get(err, 0) + 1
            if i % 100 == 99:
                print(f"prefetch {i + 1}/{len(todo)} {time.perf_counter() - t0:.0f}s", flush=True)
    cache.save()
    out = {"searches": len(todo), "requests_sent": client.request_count, "errors": errors,
           "seconds": round(time.perf_counter() - t0, 1)}
    print(json.dumps(out), flush=True)
    return out


def kept_sources(state, cid: str, gold) -> dict:
    """For each kept gold PMID, the query kind that first found it (provenance)."""
    kept = {e.pmid: e for e in (state.get("reranked_evidence") or {}).get(cid, []) if e.pmid}
    pool = {e.pmid: e for e in (state.get("retrieved_evidence") or {}).get(cid, []) if e.pmid}
    kinds = {}
    for rnd in (state.get("retrieval_v2_trail") or {}).get(cid, []):
        for q in rnd.queries:
            kinds.setdefault(q.query, q.kind)
    out = {}
    for p in gold:
        e = kept.get(p) or pool.get(p)
        if e is None:
            continue
        q = e.query or ""
        src = "europepmc" if q.startswith("europepmc: ") else "pubmed"
        out[p] = {"kept": p in kept, "source": src,
                  "kind": kinds.get(q[len("europepmc: "):] if src == "europepmc" else q, "?")}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--write-queries", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--max-usd", type=float)
    ap.add_argument("--recall", action="store_true")
    ap.add_argument("--prefetch-epmc", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--configs", default=",".join(CONFIG_NAMES))
    args = ap.parse_args(argv)
    gold, real, stored, screen = cases()
    if args.dry_run:
        print(json.dumps(dry_run(gold, real), indent=1))
    if args.write_queries:
        if not args.live or args.max_usd is None or not (0 < args.max_usd <= 2.0):
            raise SystemExit("paid calls need --live and --max-usd in (0, 2.00] (lead's hard cap)")
        est = dry_run(gold, real)
        if est["worst_case_usd"] > args.max_usd:
            raise SystemExit(f"worst-case estimate ${est['worst_case_usd']} exceeds the cap; cut the claim set")
        res = write_queries(gold, real, args.max_usd)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "spend.json").write_text(json.dumps({"dry_run": est, "live": res}, indent=1))
        print(json.dumps(res, indent=1))
    if args.prefetch_epmc:
        if args.cache is None:
            raise SystemExit("--prefetch-epmc needs --cache")
        res = prefetch_epmc(gold, real, args.cache)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "prefetch_epmc.json").write_text(json.dumps(res, indent=1))
    if args.recall:
        if args.cache is None:
            raise SystemExit("--recall needs --cache")
        recall(gold, real, stored, screen, args.cache, args.out, args.configs.split(","), args.offline)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
