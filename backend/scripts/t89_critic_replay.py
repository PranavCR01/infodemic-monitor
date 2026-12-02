"""T89: does the structured critic (CRITIC_MODE "structured", prompt critic_v2) cut noise without
missing real errors? Critic step only, on stored verifier outputs. TUNE only.

Inputs (never re-created here):
- T66 stored final states, ``evals/reports/T66/videos`` (identical to ``origin/auto/T66``);
- T78 stored final states on ``origin/eval/T78`` (fetch it by name: ``git fetch origin eval/T78``).
Each claim's stored claim, stance, verdict + rationale, reranked evidence (what the verifier saw),
retrieved evidence, search and revision counts are passed to ``critic.review_claim`` as they are.
No re-retrieval, no re-verification, no pipeline run. Golden rows: ``split == tune`` only (T88/T67
loaders), matched with T72's automatic heuristic.

Two modes, the same inputs, the same day:
- ``v1``: ``review_claim(structured=False)``, prompt critic_v1 (production today);
- ``v2``: ``review_claim(structured=True)``, prompt critic_v2 (``proposed_verdict``).
Both go through ``ModelRouter`` with routing.yaml's critique route (openai gpt-4o-2024-08-06), the
prompt swapped per mode in memory only. No default in the repo changes.

Paid: OpenAI evaluation account (proxy-injected key; ``OPENAI_API_KEY`` is a dummy). Every call goes
through ``SpendGuard`` (reserve worst case, book real usage). Every reply is cached in
``evals/reports/T89/critic_responses.json``; ``--measure`` reads the cache only.

    python scripts/t89_critic_replay.py --dry-run
    python scripts/t89_critic_replay.py --live --max-usd 3.00
    python scripts/t89_critic_replay.py --measure
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

OUT = REPO / "evals" / "reports" / "T89"
CACHE = OUT / "critic_responses.json"
ORDER = OUT / "preregistration.json"
HARD_CAP_USD = 3.00  # the lead's cap for T89
MODES = ("v1", "v2")
PROMPTS = {"v1": "critic_v1", "v2": "critic_v2"}
EXPECTED_OUTPUT_TOKENS = 220  # a forced record_critique call with 2-4 short issues


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


t88 = _load("analyze_t88", REPO / "evals" / "reports" / "T88" / "analyze_t88.py")
t67 = t88.t67

from app.core.graph import critic as cr  # noqa: E402
from app.core.graph.routing import DEFAULT_BUDGETS  # noqa: E402
from app.core.graph.stance import load_prompt  # noqa: E402


@dataclass
class Item:
    set: str
    video_id: str
    claim_id: str
    state: Any  # validated PipelineState (shared per video)
    row: dict  # T88 row: gold, reverified, stored critic decision

    @property
    def key(self) -> str:
        return f"{self.set}/{self.video_id}/{self.claim_id}"

    def args(self):
        s, cid = self.state, self.claim_id
        claim = next(c for c in s["claims"] if c.claim_id == cid)
        return dict(
            claim=claim, stance=(s.get("stance_results") or {}).get(cid),
            verification=s["verification_results"][cid],
            evidence=(s.get("reranked_evidence") or {}).get(cid, []),
            retrieved=(s.get("retrieved_evidence") or {}).get(cid, []),
            attempts=(s.get("retrieval_attempts") or {}).get(cid, 0),
            revisions=(s.get("verification_revisions") or {}).get(cid, 0),
        )

    @property
    def model_eligible(self) -> bool:  # review_claim calls the model only when evidence was shown
        return bool((self.state.get("reranked_evidence") or {}).get(self.claim_id))


def load_items() -> tuple[list[Item], dict, dict]:
    from collections import defaultdict

    gold, gclaims_list = t67.tune_rows()
    assert all(r["split"] == "tune" for r in gold.values())  # FIREWALL: tune rows only
    gclaims: dict[str, list[dict]] = defaultdict(list)
    for r in gclaims_list:
        gclaims[r["video_id"]].append(r)
    ann = json.loads((REPO / "evals" / "reports" / "T88" / "annotations.json").read_text())["annotations"]
    sets = {"T66": t88.load_t66(), "T78": t88.load_t78("origin/eval/T78")}
    items: list[Item] = []
    states: dict = {}
    for name, videos in sets.items():
        for vid, rec in videos:
            assert gold[vid]["split"] == "tune", vid
            raw = rec["state"]
            rows = t88.claim_rows_state(name, vid, raw, ann)
            t88.attach_gold(rows, gclaims)
            st = t67._STATE.validate_python(raw)
            states[(name, vid)] = (rec, st)
            for r in rows:
                items.append(Item(name, vid, r["claim_id"], st, r))
    return items, gold, states


def priority(items: list[Item]) -> list[Item]:
    """Pre-registered run order (written to preregistration.json before any paid call):
    tier R: gold-matched claims whose stored verdict DISAGREES with gold (the recall set, (c));
    tier A: gold-matched claims whose stored verdict AGREES with gold (the false-alarm set, (d));
    tier U: every other claim (only for (a), (b), (e)).
    R and A are interleaved 3:2 (R R R A A R R R A A ...) until both run out, then U. Inside each
    tier: a fixed hash order (sha256 of the key), so no claim is chosen by its content. Only
    model-eligible claims (evidence shown to the verifier) cost anything; the rest are run free."""
    def tier(i: Item) -> str:
        g = i.row.get("gold_verdict")
        if g and i.row["verdict_after"] != g:
            return "R"
        return "A" if g else "U"

    def h(i: Item) -> str:
        return hashlib.sha256(i.key.encode()).hexdigest()

    tiers = {t: sorted([i for i in items if tier(i) == t], key=h) for t in "RAU"}
    out: list[Item] = []
    r, a = tiers["R"], tiers["A"]
    while r or a:
        out += r[:3] + a[:2]
        r, a = r[3:], a[2:]
    return out + tiers["U"]


def tier_of(i: Item) -> str:
    g = i.row.get("gold_verdict")
    if g and i.row["verdict_after"] != g:
        return "R"
    return "A" if g else "U"


# ------------------------------------------------------------------ callers


class CachedCaller:
    """Answers from the cache; on a miss calls the router (live) or raises (measure) or records
    the request (dry run)."""

    def __init__(self, mode: str, cache: dict, router=None, *, dry: bool = False):
        self.mode, self.cache, self.router, self.dry = mode, cache, router, dry
        self.key: Optional[str] = None
        self.requests: list[tuple[str, dict, str]] = []
        self.misses = 0

    def route(self, step):
        return self.router.route(step) if self.router else None

    def call(self, step: str, input: Any, *, system: Optional[str] = None):
        ck = f"{self.mode}|{self.key}"
        hit = self.cache.get(ck)
        if hit is not None:
            return _Result(hit["output"], _Rec(hit.get("model"), PROMPTS[self.mode]))
        if self.dry:
            self.requests.append((ck, input, system or ""))
            raise _DryRun()
        if self.router is None:
            self.misses += 1
            raise KeyError(f"cache miss {ck} in --measure")
        t0 = time.time()
        res = self.router.call(step, input, system=system)
        rec = res.record
        self.cache[ck] = {"output": res.output, "model": rec.model, "response_model": rec.response_model,
                          "prompt_version": rec.prompt_version, "input_tokens": rec.input_tokens,
                          "output_tokens": rec.output_tokens, "cost_usd": rec.cost_usd,
                          "latency_ms": rec.latency_ms, "attempts": rec.attempts,
                          "fallback_used": rec.fallback_used, "wall_s": round(time.time() - t0, 2)}
        return res


class _DryRun(Exception):
    pass


@dataclass
class _Result:
    output: Any
    record: Any = None


@dataclass
class _Rec:
    model: Optional[str]
    prompt_version: Optional[str]


def review(item: Item, mode: str, caller: CachedCaller):
    caller.key = item.key
    a = item.args()
    return cr.review_claim(
        a["claim"], a["stance"], a["verification"], a["evidence"], caller,
        load_prompt(PROMPTS[mode]), PROMPTS[mode],
        retrieved=a["retrieved"], attempts=a["attempts"], revisions=a["revisions"],
        budgets=DEFAULT_BUDGETS, structured=(mode == "v2"),
    )


def router_for(mode: str, guard=None):
    from app.core.routing.clients import default_clients
    from app.core.routing.config import load_routing
    from app.core.routing.router import ModelRouter

    base = load_routing()
    route = base.route(cr.STEP)
    assert route.provider == "openai" and route.model == "gpt-4o-2024-08-06" and route.prompt == "critic_v1", route
    data = base.model_dump()
    data["steps"][cr.STEP]["prompt"] = PROMPTS[mode]  # in memory only
    cfg = type(base).model_validate(data)
    clients = default_clients(openai_api_key=os.environ.get("OPENAI_API_KEY") or "sk-dummy-proxy-injects")
    clients = {"openai": guard.wrap(clients["openai"]) if guard else clients["openai"]}  # no anthropic client
    return ModelRouter(cfg, clients), cfg


# ------------------------------------------------------------------ dry run


def dry_run(items: list[Item]) -> dict:
    from app.core.routing.config import load_routing
    from app.evaluation.routing_experiment.cost import estimate_input_tokens, price_usd

    price = load_routing().price("gpt-4o-2024-08-06")
    per: list[dict] = []
    for it in priority(items):
        row = {"key": it.key, "eligible": it.model_eligible, "usd_expected": 0.0, "usd_worst": 0.0, "in_tok": 0}
        for mode in MODES:
            c = CachedCaller(mode, {}, dry=True)
            try:
                review(it, mode, c)
            except _DryRun:
                pass
            for _ck, req, system in c.requests:
                tok = estimate_input_tokens(system, req)
                row["in_tok"] += tok
                row["usd_expected"] += price_usd(price, tok, EXPECTED_OUTPUT_TOKENS)
                row["usd_worst"] += price_usd(price, tok * 1.25, req.get("max_tokens", 1024))
        per.append(row)
    elig = [r for r in per if r["eligible"]]
    cum, cum_w, n_fit_exp, n_fit_worst = 0.0, 0.0, 0, 0
    for r in elig:
        cum += r["usd_expected"]
        cum_w += r["usd_worst"]
        if cum <= HARD_CAP_USD * 0.95:
            n_fit_exp += 1
        if cum_w <= HARD_CAP_USD:
            n_fit_worst += 1
    return {
        "claims": len(per), "model_eligible_claims": len(elig),
        "calls_all": 2 * len(elig),
        "expected_usd_all": round(sum(r["usd_expected"] for r in elig), 3),
        "worst_usd_all": round(sum(r["usd_worst"] for r in elig), 3),
        "expected_usd_per_pair_mean": round(sum(r["usd_expected"] for r in elig) / max(1, len(elig)), 4),
        "input_tokens_per_call_mean": round(sum(r["in_tok"] for r in elig) / max(1, 2 * len(elig))),
        "pairs_within_cap_expected": n_fit_exp, "pairs_within_cap_worst_case": n_fit_worst,
        "order": [r["key"] for r in per],
        "per_claim": per,
    }


# ------------------------------------------------------------------ live


def live(items: list[Item], max_usd: float) -> dict:
    from app.core.routing.config import load_routing
    from app.evaluation.routing_experiment.cost import SpendGuard, SpendCapReached

    assert 0 < max_usd <= HARD_CAP_USD, max_usd
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    guard = SpendGuard(cap_usd=float(max_usd), pricing=dict(load_routing().pricing))
    callers = {m: CachedCaller(m, cache, router_for(m, guard)[0]) for m in MODES}
    order = json.loads(ORDER.read_text())["order"]
    by_key = {i.key: i for i in items}
    done, stopped, errors = 0, None, []
    for k in order:
        it = by_key[k]
        if not it.model_eligible:
            continue
        if all(f"{m}|{k}" in cache for m in MODES):
            done += 1
            continue
        snapshot = {m: cache.get(f"{m}|{k}") for m in MODES}
        try:
            for m in MODES:
                guard.check()
                _res, errs = review(it, m, callers[m])
                if any("model call failed" in e.message for e in errs):
                    raise RuntimeError(f"{m} {k}: {[e.message for e in errs]}")
        except (SpendCapReached, RuntimeError) as exc:
            # incomplete pair: drop the half so only complete pairs count (spend is still booked)
            for m in MODES:
                if snapshot[m] is None:
                    cache.pop(f"{m}|{k}", None)
            if isinstance(exc, SpendCapReached) or guard.exhausted:
                stopped = str(exc)
                break
            errors.append(str(exc)[:300])
            if len(errors) >= 5:
                stopped = "5 call errors"
                break
            continue
        finally:
            CACHE.write_text(json.dumps(cache, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
        done += 1
        if done % 10 == 0:
            print(f"pairs={done} spent=${guard.spent_usd:.4f} calls={guard.calls}", flush=True)
    summary = {"pairs_complete": done, "stopped": stopped, "errors": errors, **guard.summary()}
    prev = json.loads((OUT / "spend.json").read_text()) if (OUT / "spend.json").exists() else {}
    prev.setdefault("live_runs", []).append(summary)
    prev["spent_usd_total"] = round(sum(r["spent_usd"] for r in prev["live_runs"]), 6)
    (OUT / "spend.json").write_text(json.dumps(prev, indent=1) + "\n")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--live", action="store_true")
    g.add_argument("--measure", action="store_true")
    ap.add_argument("--max-usd", type=float)
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    items, gold, states = load_items()
    if a.dry_run:
        est = dry_run(items)
        (OUT / "dry_run.json").write_text(json.dumps(est, indent=1) + "\n")
        print(json.dumps({k: v for k, v in est.items() if k not in ("order", "per_claim")}, indent=1))
    elif a.live:
        if a.max_usd is None or not (0 < a.max_usd <= HARD_CAP_USD):
            raise SystemExit(f"--live needs --max-usd in (0, {HARD_CAP_USD:.2f}]")
        assert ORDER.exists(), "commit preregistration.json before any paid call"
        print(json.dumps(live(items, a.max_usd), indent=1))
    else:
        import t89_measure

        t89_measure.main(items, gold, states)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
