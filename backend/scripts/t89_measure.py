"""T89 measurement from the cached critic replies (no model call). Called by
``t89_critic_replay.py --measure``. Writes ``evals/reports/T89/results.json`` and the blind annotation
queue ``annotation_queue.json`` (challenge issues of both modes, shuffled, mode and gold hidden).

Definitions are the pre-registered ones in ``evals/reports/T89/preregistration.json``.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
from collections import Counter, defaultdict

import t89_critic_replay as t

from app.core.graph import critic as cr
from app.core.graph.routing import DEFAULT_BUDGETS

OUT = t.OUT
DECISIONS = ("APPROVE", "REVISE_VERIFICATION", "RETRIEVE_MORE", "ESCALATE")


def _v(x):
    return getattr(x, "value", x)


def blind_id(key: str, mode: str) -> str:
    return hashlib.sha256(f"t89-blind|{mode}|{key}".encode()).hexdigest()[:10]


def code_only(item):
    a = item.args()
    res, _ = cr.review_claim(a["claim"], a["stance"], a["verification"], a["evidence"], None,
                             retrieved=a["retrieved"], attempts=a["attempts"], revisions=a["revisions"],
                             budgets=DEFAULT_BUDGETS)
    return res


def claim_result(item, mode, cache) -> dict:
    caller = t.CachedCaller(mode, cache)
    res, errs = t.review(item, mode, caller)
    raw = cache.get(f"{mode}|{item.key}")
    out = (raw or {}).get("output") or {}
    checks = list(res.checks)
    proposed = next((c.split(":", 2)[2] for c in checks if c.startswith("model:proposed:")), None)
    model_decision = out.get("decision") if isinstance(out, dict) else None
    guardrail = "guardrail" in checks
    return {
        "result": res,
        "decision": _v(res.decision),
        "challenged": _v(res.decision) != "APPROVE",
        "model_decision_raw": model_decision,
        "model_challenged_counted": ("model" in checks and model_decision not in (None, "APPROVE")
                                     and "model:revise_not_counted" not in checks),
        "code_findings": [c for c in checks if c.startswith("code:")],
        "revise_not_counted": "model:revise_not_counted" in checks,
        "proposed_verdict": proposed,
        "invalid": guardrail,
        "errors": [e.message for e in errs],
        "issues_model": [i for i in (out.get("issues") or [])] if isinstance(out, dict) else [],
        "cost_usd": (raw or {}).get("cost_usd"),
        "input_tokens": (raw or {}).get("input_tokens"),
        "output_tokens": (raw or {}).get("output_tokens"),
        "response_model": (raw or {}).get("response_model"),
    }


def rate(n, d):
    return {"n": n, "of": d, "share": round(n / d, 3) if d else None}


def main(items, gold, states) -> int:
    cache = json.loads(t.CACHE.read_text()) if t.CACHE.exists() else {}
    prereg = json.loads(t.ORDER.read_text())
    by_key = {i.key: i for i in items}
    done = [by_key[k] for k in prereg["order"]
            if by_key[k].model_eligible and all(f"{m}|{k}" in cache for m in t.MODES)]
    res = {m: {i.key: claim_result(i, m, cache) for i in done} for m in t.MODES}

    # ------------------------------------------------------------ blind annotation queue
    ann_path = OUT / "annotations_t89.json"
    ann = json.loads(ann_path.read_text())["annotations"] if ann_path.exists() else {}
    queue = []
    for m in t.MODES:
        for i in done:
            r = res[m][i.key]
            if r["model_challenged_counted"] or r["revise_not_counted"]:
                a = i.args()
                queue.append({"id": blind_id(i.key, m), "claim": a["claim"].claim_text,
                              "verdict_under_review": _v(a["verification"].verdict),
                              "decision": r["model_decision_raw"], "issues": r["issues_model"]})
    queue.sort(key=lambda q: q["id"])
    (OUT / "annotation_queue.json").write_text(json.dumps(queue, indent=1, ensure_ascii=False) + "\n")

    def agree(key, m):
        a = ann.get(blind_id(key, m))
        return None if a is None else a["category"] in ("agrees_explicit", "agrees_implicit")

    # ------------------------------------------------------------ per mode
    R = [i for i in done if t.tier_of(i) == "R"]
    A = [i for i in done if t.tier_of(i) == "A"]
    per_mode = {}
    for m in t.MODES:
        rm = res[m]
        ch = [i for i in done if rm[i.key]["challenged"]]
        mch = [i for i in done if rm[i.key]["model_challenged_counted"]]
        ag = [agree(i.key, m) for i in mch]
        costs = [rm[i.key]["cost_usd"] for i in done if rm[i.key]["cost_usd"] is not None]
        per_mode[m] = {
            "a_challenge_rate": rate(len(ch), len(done)),
            "a_model_challenge_rate": rate(len(mch), len(done)),
            "a_decisions": dict(Counter(rm[i.key]["decision"] for i in done)),
            "a_model_decisions_raw": dict(Counter(rm[i.key]["model_decision_raw"] for i in done)),
            "b_agree_share_blind_annotation": {**rate(sum(1 for x in ag if x), sum(1 for x in ag if x is not None)),
                                               "unannotated": sum(1 for x in ag if x is None)},
            "c_recall": rate(sum(rm[i.key]["challenged"] for i in R), len(R)),
            "c_recall_model_layer": rate(sum(rm[i.key]["model_challenged_counted"] for i in R), len(R)),
            "d_false_alarm": rate(sum(rm[i.key]["challenged"] for i in A), len(A)),
            "d_false_alarm_model_layer": rate(sum(rm[i.key]["model_challenged_counted"] for i in A), len(A)),
            "g_cost_usd_total": round(sum(costs), 4),
            "g_cost_usd_per_claim": round(sum(costs) / len(costs), 5) if costs else None,
            "g_tokens_per_call": {"input": round(sum(rm[i.key]["input_tokens"] or 0 for i in done) / max(1, len(done))),
                                  "output": round(sum(rm[i.key]["output_tokens"] or 0 for i in done) / max(1, len(done)))},
            "response_models": dict(Counter(rm[i.key]["response_model"] for i in done)),
        }
    v2 = res["v2"]
    per_mode["v2"]["b_agree_share_structured_field"] = rate(
        sum(1 for i in done if v2[i.key]["model_challenged_counted"] and v2[i.key]["proposed_verdict"]
            == i.row["verdict_after"]),
        sum(1 for i in done if v2[i.key]["model_challenged_counted"]))
    per_mode["v2"]["revise_not_counted"] = sum(v2[i.key]["revise_not_counted"] for i in done)
    per_mode["v2"]["c_proposed_matches_gold"] = {
        "on_R_all": rate(sum(v2[i.key]["proposed_verdict"] == i.row["gold_verdict"] for i in R), len(R)),
        "on_R_challenged": rate(sum(v2[i.key]["challenged"] and v2[i.key]["proposed_verdict"] == i.row["gold_verdict"]
                                    for i in R), sum(v2[i.key]["challenged"] for i in R)),
        "on_A_proposed_differs_from_gold": rate(sum(v2[i.key]["proposed_verdict"] not in (None, i.row["gold_verdict"])
                                                    for i in A), len(A)),
    }
    per_mode["v2"]["f_invalid"] = {**rate(sum(v2[i.key]["invalid"] for i in done), len(done)),
                                   "missing_proposed_verdict": sum(v2[i.key]["proposed_verdict"] is None
                                                                   and not v2[i.key]["invalid"] for i in done),
                                   "errors": sorted({e for i in done for e in v2[i.key]["errors"]})}
    per_mode["v1"]["f_invalid"] = rate(sum(res["v1"][i.key]["invalid"] for i in done), len(done))

    # paired
    def disc(S, field="challenged"):
        v1o = [i.key for i in S if res["v1"][i.key][field] and not v2[i.key][field]]
        v2o = [i.key for i in S if v2[i.key][field] and not res["v1"][i.key][field]]
        both = sum(res["v1"][i.key][field] and v2[i.key][field] for i in S)
        return {"both": both, "v1_only": len(v1o), "v2_only": len(v2o), "v1_only_keys": v1o, "v2_only_keys": v2o,
                "mcnemar_exact_p": mcnemar(len(v1o), len(v2o))}

    paired = {"all": disc(done), "R": disc(R), "A": disc(A)}

    # stratify by whether the stored loop had re-verified the claim
    strat = {}
    for label, S in (("reverified", [i for i in R if i.row["reverified"]]),
                     ("never_reverified", [i for i in R if not i.row["reverified"]])):
        strat[label] = {m: rate(sum(res[m][i.key]["challenged"] for i in S), len(S)) for m in t.MODES}

    # ------------------------------------------------------------ (e) judge replay
    e = judge_replay(items, states, res, gold)

    # ------------------------------------------------------------ decision rule
    rule = apply_rule(prereg["decision_rule"], per_mode, paired, e, len(R))

    covered = {"pairs": len(done), "R": len(R), "A": len(A), "U": len(done) - len(R) - len(A),
               "by_set": dict(Counter(i.set for i in done)),
               "reverified_by_stored_loop": sum(i.row["reverified"] for i in done),
               "never_reverified": sum(not i.row["reverified"] for i in done),
               "stored_critic_last_decision": dict(Counter(i.row["critic_decision"] for i in done))}
    out = {"task": "T89", "code_revision": t67_rev(), "covered": covered, "per_mode": per_mode,
           "paired": paired, "R_by_stored_loop": strat, "e_judge_replay": e, "decision": rule,
           "claims": [{"key": i.key, "tier": t.tier_of(i), "verdict": i.row["verdict_after"],
                       "gold": i.row.get("gold_verdict"), "reverified": i.row["reverified"],
                       "stored_critic": i.row["critic_decision"],
                       **{f"{m}_{k}": res[m][i.key][k] for m in t.MODES for k in
                          ("decision", "model_decision_raw", "proposed_verdict", "code_findings", "invalid")},
                       **{f"{m}_agree": agree(i.key, m) for m in t.MODES}} for i in done]}
    (OUT / "results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str) + "\n")
    print(json.dumps({k: out[k] for k in ("covered", "decision")}, indent=1, default=str))
    for m in t.MODES:
        pm = per_mode[m]
        print(m, {k: pm[k] for k in ("a_challenge_rate", "b_agree_share_blind_annotation", "c_recall",
                                     "d_false_alarm", "g_cost_usd_per_claim")})
    print("paired", {k: {kk: v[kk] for kk in ("both", "v1_only", "v2_only", "mcnemar_exact_p")} for k, v in paired.items()})
    return 0


def t67_rev():
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=t.REPO, capture_output=True,
                          text=True).stdout.strip()


def mcnemar(b: int, c: int):
    n = b + c
    if n == 0:
        return None
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return round(min(1.0, 2 * p), 4)


def judge_replay(items, states, res, gold) -> dict:
    """Each video's state with critic_results replaced: claims run in this task get that mode's review;
    every other claim gets the code-only review (free, identical in both modes). Also: as stored, and
    code-only everywhere. Policies as T88: T66 v1 + T64 guard; T78 v2 as run."""
    t78_switches = json.loads(subprocess.run(
        ["git", "show", "origin/eval/T78:evals/reports/T78/preflight.json"], cwd=t.REPO,
        capture_output=True, text=True, check=True).stdout)["applied"]
    t78_over = {k: v for k, v in t78_switches.items() if t.t88.rt.LABEL_POLICIES["v2"].get(k) != v}
    by_video = defaultdict(list)
    for i in items:
        by_video[(i.set, i.video_id)].append(i)
    out = {}
    for (setname, vid), its in sorted(by_video.items(), key=lambda kv: (kv[0][0], int(kv[0][1][1:]))):
        rec, st = states[(setname, vid)]
        base = t.t67.apply_t64_guard(st) if setname == "T66" else st
        pol, over = ("v1", {}) if setname == "T66" else ("v2", t78_over)
        covered = [i for i in its if i.key in res["v1"]]
        row = {"gold": gold[vid]["video_level_label"], "claims": len(its), "claims_run": len(covered)}
        with t.t88.policy(pol, **over):
            row["as_stored"] = t.t88.judge(base)
            code = {i.claim_id: code_only(i) for i in its}
            s = dict(base)
            s["critic_results"] = dict(code)
            row["code_only"] = t.t88.judge(s)
            for m in t.MODES:
                s = dict(base)
                crs = dict(code)
                for i in covered:
                    crs[i.claim_id] = res[m][i.key]["result"]
                s["critic_results"] = crs
                row[m] = t.t88.judge(s)
        out.setdefault(setname, {})[vid] = row
    summ = {}
    for setname, vids in out.items():
        rows18 = {v: r for v, r in vids.items() if setname == "T66" or v not in ("v21", "v135")}
        s = {"videos": len(rows18)}
        for k in ("as_stored", "code_only", "v1", "v2"):
            rc = Counter()
            for r in rows18.values():
                rc.update(r[k]["reason_counts"])
            s[k] = {"correct": sum(r[k]["label"] == r["gold"] for r in rows18.values()),
                    "sent_to_review": sum(r[k]["review"] for r in rows18.values()),
                    "budget_exhausted": rc.get("budget_exhausted", 0),
                    "second_check_disagreed": rc.get("second_check_disagreed", 0),
                    "critic_escalated": rc.get("critic_escalated", 0),
                    "guardrail": rc.get("guardrail", 0),
                    "reason_counts": dict(sorted(rc.items()))}
        s["label_changes_v2_vs_v1"] = [{"video": v, "gold": r["gold"], "v1": r["v1"]["label"], "v2": r["v2"]["label"]}
                                       for v, r in rows18.items() if r["v1"]["label"] != r["v2"]["label"]]
        s["videos_fully_run"] = sum(r["claims_run"] == r["claims"] for r in rows18.values())
        summ[setname] = s
    v71 = out.get("T78", {}).get("v71")
    summ["T78_v71_review"] = None if v71 is None else {
        "claims_run": v71["claims_run"], "of": v71["claims"],
        **{k: {"review": v71[k]["review"], "reasons": v71[k]["reason_counts"]} for k in ("as_stored", "v1", "v2")}}
    return {"summary": summ, "videos": out}


def apply_rule(rule: dict, pm: dict, paired: dict, e: dict, nR: int) -> dict:
    v1, v2 = pm["v1"], pm["v2"]
    checks = {}
    a1, a2 = v1["a_challenge_rate"]["share"], v2["a_challenge_rate"]["share"]
    checks["a_drops"] = a1 is not None and a2 is not None and (a1 - a2) >= rule["a_min_drop_pp"] / 100
    b1, b2 = v1["b_agree_share_blind_annotation"]["share"], v2["b_agree_share_blind_annotation"]["share"]
    unann = v1["b_agree_share_blind_annotation"]["unannotated"] + v2["b_agree_share_blind_annotation"]["unannotated"]
    checks["b_drops"] = (unann == 0 and b1 is not None and b2 is not None
                         and b2 <= rule["b_max_share_v2"] and b2 <= b1 * rule["b_max_ratio_to_v1"])
    net_loss = paired["R"]["v1_only"] - paired["R"]["v2_only"]
    allowed = max(rule["c_net_loss_min_claims"], math.ceil(rule["c_net_loss_share"] * nR))
    checks["c_not_worse"] = net_loss <= allowed
    checks["f_invalid_ok"] = (v2["f_invalid"]["share"] or 0) <= rule["f_max_invalid_share"]
    s = e["summary"]
    checks["e_labels_not_worse"] = all(s[k]["v2"]["correct"] >= s[k]["v1"]["correct"] for k in ("T66", "T78"))
    return {"checks": checks, "c_net_loss": net_loss, "c_allowed_net_loss": allowed,
            "recommend_structured_on": all(checks.values())}
