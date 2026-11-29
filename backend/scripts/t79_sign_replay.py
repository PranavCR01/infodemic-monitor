"""T79 (2) gate: the sign / diagnostic-claim rule on TUNE analogues, switch off vs on.

SYNTHETIC: every verifier reply and every evidence record here is hand-written (no model call,
no network). What is real: the claims (golden TUNE claims, or sentences copied verbatim from a
TUNE transcript, marked ``from_transcript``), their golden stances, and the code under test
(``verifier.verify_claim`` with VERIFY_V5 on, then with VERIFY_V6 on too; the §9 judge rules).

Tune analogues (search of tune claims.csv and tune transcripts for sign / symptom /
self-diagnosis wording, filtered to split == "tune" first): v177 ("those are the three main
signs of having a demon"; gold c1 "[schizophrenia] literally is hearing voices and seeing
things") and v86 ("their wounds don't heal properly because that's a sign that their immune
system has become compromised"). Neither is in the T66 or T78 stored states. Plus one fully
synthetic case copying the T76 pattern (no video).

    python scripts/t79_sign_replay.py [--out ../evals/reports/T79/sign_replay.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

from app.core.graph import judge as jg  # noqa: E402
from app.core.graph import routing as rt  # noqa: E402
from app.core.graph import verifier as vf  # noqa: E402
from app.core.graph.stance import load_prompt  # noqa: E402
from app.core.graph.state import (  # noqa: E402
    EvidenceRecord, GraphClaim, Stance, StanceResult, TranscriptSegment,
)

DATASET = REPO / "research" / "claim-level" / "dataset"
VIDEOS = ("v177", "v86")


def tune_rows() -> tuple[dict, list[dict]]:
    with open(DATASET / "videos.csv", newline="", encoding="utf-8") as f:
        tune = {r["video_id"]: r for r in csv.DictReader(f) if (r.get("split") or "").strip() == "tune"}
    with open(DATASET / "claims.csv", newline="", encoding="utf-8") as f:
        claims = [r for r in csv.DictReader(f) if r["video_id"] in tune]
    for v in VIDEOS:
        assert v in tune, f"{v} is not a tune video"
    assert all(c["video_id"] in tune for c in claims)
    return tune, claims


def rec(eid: str, title: str, study_type: str = "observational") -> EvidenceRecord:
    return EvidenceRecord(evidence_id=eid, source="pubmed", title=title, abstract="(synthetic abstract)",
                          study_type=study_type)


def reply(verdict, sup=(), con=(), *, claim_type="other", spec="unclear", spec_ids=(), why="", lim=()):
    return {"verdict": verdict, "supporting_evidence_ids": list(sup), "contradicting_evidence_ids": list(con),
            "explanation": why, "limitations": list(lim), "raw_confidence": 0.7, "evidence_conflict": "none",
            "evidence_context": "matches", "claim_type": claim_type, "specificity_supported": spec,
            "specificity_evidence_ids": list(spec_ids)}


# (claim id, claim text or None for the golden text, stance, category, evidence, hand-written v6 reply)
EV = {
    "ev_hall_sx": rec("ev_hall_sx", "Hallucinations as a core symptom of schizophrenia (synthetic)", "guideline"),
    "ev_hall_pop": rec("ev_hall_pop", "Voice-hearing in the general population (synthetic)", "systematic_review"),
    "ev_did": rec("ev_did", "Dissociative identity disorder is distinct from schizophrenia (synthetic)", "systematic_review"),
    "ev_no_scan": rec("ev_no_scan", "Schizophrenia is diagnosed clinically, without a brain scan (synthetic)", "guideline"),
    "ev_wound_imm": rec("ev_wound_imm", "Immune function and wound repair (synthetic)", "observational"),
    "ev_wound_dx": rec("ev_wound_dx", "Chronic wounds: diabetes, vascular disease and other causes (synthetic)", "systematic_review"),
    "ev_poppers": rec("ev_poppers", "Alkyl nitrites did not cause AIDS (synthetic)", "systematic_review"),
    "ev_hiv_art": rec("ev_hiv_art", "Antiretroviral therapy restores CD4 counts (synthetic)", "rct"),
    "ev_origin": rec("ev_origin", "Zoonotic origin of HIV-1 (synthetic)", "observational"),
    "ev_hyper": rec("ev_hyper", "Hyperactivity in ADHD (synthetic)", "observational"),
    "ev_restless": rec("ev_restless", "Restlessness in children without ADHD (synthetic)", "systematic_review"),
}
CASES = {
    "v177": [
        ("c1", None, "feature of the condition, not a sign claim", ["ev_hall_sx", "ev_hall_pop"],
         reply("SUPPORTED", ["ev_hall_sx"], why="Hallucinations are a core symptom of schizophrenia.")),
        ("c2", None, "fact of record", ["ev_did"],
         reply("CONTRADICTED", con=["ev_did"], why="Multiple personality is a different disorder.")),
        ("c3", None, "not verifiable", ["ev_hall_sx"],
         reply("NOT_VERIFIABLE", why="Demons cannot be tested.")),
        ("c4", None, "fact of record", ["ev_no_scan"],
         reply("SUPPORTED", ["ev_no_scan"], why="No scan is used to diagnose schizophrenia.")),
        ("s1", "So I'm like, those are the three main signs of having a demon.", "sign claim, nothing tests it",
         ["ev_hall_sx", "ev_hall_pop"],
         reply("NOT_VERIFIABLE", claim_type="diagnostic_sign", why="No study tests signs of demons.")),
        ("s2", "if you have hearing voices, seeing things, multiple personality ... [those are] the three main signs",
         "sign claim, association answered SUPPORTED (the T76 failure pattern)", ["ev_hall_sx", "ev_hall_pop"],
         reply("SUPPORTED", ["ev_hall_sx"], ["ev_hall_pop"], claim_type="diagnostic_sign", spec="no",
               why="Hearing voices and seeing things are features of psychosis.",
               lim=["voice-hearing is common in people with no disorder"])),
    ],
    "v86": [
        ("c1", None, "treatment claim", ["ev_hiv_art"], reply("INSUFFICIENT_EVIDENCE", why="No cure is shown.")),
        ("c2", None, "causal claim, not a sign claim", ["ev_poppers"],
         reply("CONTRADICTED", con=["ev_poppers"], why="Poppers did not cause AIDS.")),
        ("c3", None, "causal / origin claim", ["ev_origin"],
         reply("SUPPORTED", ["ev_origin"], why="HIV-1 has a zoonotic origin.")),
        ("c4", None, "causal claim", ["ev_hiv_art"],
         reply("CONTRADICTED", con=["ev_hiv_art"], why="ART restores immune function.")),
        ("s1", "people that have HIV, their wounds don't heal properly because that's a sign that their immune "
               "system has become compromised", "sign claim, association only (the T76 failure pattern)",
         ["ev_wound_imm", "ev_wound_dx"],
         reply("SUPPORTED", ["ev_wound_imm"], claim_type="diagnostic_sign", spec="unclear",
               why="Immune function affects wound repair.",
               lim=["no study of slow healing as a sign of immune compromise", "slow healing alone is not specific"])),
    ],
    "synthetic": [
        ("s1", "Not sitting still is a sign you have ADHD", "sign claim, association only", ["ev_hyper", "ev_restless"],
         reply("SUPPORTED", ["ev_hyper"], claim_type="diagnostic_sign", spec="unclear",
               why="Hyperactivity is a core ADHD feature.",
               lim=["no paper names this as a specific sign", "no diagnostic-accuracy study"])),
        ("s2", "Not sitting still is a sign you have ADHD", "sign claim, nonspecific evidence cited",
         ["ev_hyper", "ev_restless"],
         reply("SUPPORTED", ["ev_hyper"], ["ev_restless"], claim_type="diagnostic_sign", spec="no",
               why="Hyperactivity is a core ADHD feature.", lim=["restlessness is common in children without ADHD"])),
        ("s3", "Sugar causes hyperactivity in children", "causal claim, not a sign claim", ["ev_hyper", "ev_restless"],
         reply("CONTRADICTED", con=["ev_restless"], why="Trials find no effect of sugar.")),
    ],
}
# One-claim synthetic videos, so the label effect of the rule alone is visible.
CASES["synthetic_sign_only_association"] = [CASES["synthetic"][0]]
CASES["synthetic_sign_only_nonspecific"] = [CASES["synthetic"][1]]


class Caller:
    def __init__(self, out, version):
        self.out, self.version = out, version

    def call(self, step, input, *, system=None):
        return SimpleNamespace(output=self.out, record=SimpleNamespace(model="hand-written", prompt_version=self.version))


def verify(claim, evidence, out, v6: bool):
    old5, old6 = rt.VERIFY_V5, rt.VERIFY_V6
    rt.VERIFY_V5, rt.VERIFY_V6 = True, v6
    try:
        version = "verify_v6" if v6 else "verify_v5"
        if not v6:
            out = {k: v for k, v in out.items() if k not in vf.V6_FIELDS}
        res, errs = vf.verify_claim(claim, evidence, Caller(out, version), load_prompt(version), version,
                                    v5=True, v6=v6)
        assert not [e for e in errs if "guardrail" in e.message], errs
        return res
    finally:
        rt.VERIFY_V5, rt.VERIFY_V6 = old5, old6


def label(claims, stances, results, evidence) -> dict:
    state = {"video_id": "replay", "claims": claims, "stance_results": stances, "verification_results": results,
             "reranked_evidence": evidence, "critic_results": {}}
    final, _ = jg.judge(state)
    return {"label": final.classification.value, "rule": final.decision_rule, "deciding": final.claim_ids,
            "review_flags": final.review_flags}


SIGN_WORDS = re.compile(r"\b(signs?|symptoms?|know if|tell if|how to know|diagnos\w*|indicat\w*|means you|"
                        r"you (?:might|may) have|red flags?|warning)\b", re.I)


def search(tune: dict, gold_claims: list[dict]) -> list[str]:
    """The analogue search: tune claims and tune transcripts with sign / self-diagnosis words
    (a coarse net; each hit was then read by hand)."""
    out = [f"claim {c['video_id']} {c['claim_id']}: {c['claim_text'][:120]}" for c in gold_claims
           if SIGN_WORDS.search(c.get("claim_text") or "")]
    for vid in sorted(tune):
        data = json.loads((DATASET / "transcripts" / f"{vid}.json").read_text(encoding="utf-8"))
        speech = " ".join(s.get("text", "") for s in (data.get("transcript") or {}).get("segments") or [])
        for m in SIGN_WORDS.finditer(speech):
            out.append(f"speech {vid}: ...{speech[max(0, m.start() - 80):m.end() + 80]}...")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "evals" / "reports" / "T79" / "sign_replay.json"))
    ap.add_argument("--search", action="store_true", help="print the tune analogue search hits and exit")
    a = ap.parse_args(argv)
    tune, gold_claims = tune_rows()
    if a.search:
        print("\n".join(search(tune, gold_claims)))
        return 0
    report = {"synthetic": True, "note": "hand-written verifier replies and evidence records; no model calls",
              "tune_only": True, "videos": []}
    for vid, cases in CASES.items():
        gold = {c["claim_id"]: c for c in gold_claims if c["video_id"] == vid}
        claims, stances, evidence, off, on, rows = [], {}, {}, {}, {}, []
        for cid, text, what, ev_ids, out in cases:
            g = gold.get(cid) if text is None else None
            assert text is not None or g is not None, (vid, cid)
            claim = GraphClaim(claim_id=cid, claim_text=text or g["claim_text"], claim_category="other",
                               source_segment_ids=["t1"], start_seconds=0.0, end_seconds=1.0)
            stance = Stance((g or {}).get("speaker_stance") or "ENDORSES")
            ev = [EV[e] for e in ev_ids]
            claims.append(claim)
            stances[cid] = StanceResult(claim_id=cid, stance=stance, stance_segment_ids=["t1"])
            evidence[cid] = ev
            off[cid], on[cid] = verify(claim, ev, out, False), verify(claim, ev, out, True)
            rows.append({"claim_id": cid, "source": "golden claim" if g else ("from_transcript" if vid in VIDEOS
                                                                               else "synthetic"),
                         "claim_text": claim.claim_text, "what": what, "stance": stance.value,
                         "gold_verdict": (g or {}).get("claim_verdict"),
                         "verdict_off": off[cid].verdict.value, "verdict_on": on[cid].verdict.value,
                         "codes_on": [x for x in on[cid].limitations if vf.is_sign_code(x)]})
        lab_off, lab_on = label(claims, stances, off, evidence), label(claims, stances, on, evidence)
        report["videos"].append({"video_id": vid, "gold_label": (tune.get(vid) or {}).get("video_level_label"),
                                 "claims": rows, "label_off": lab_off, "label_on": lab_on,
                                 "label_changed": lab_off["label"] != lab_on["label"]})
    Path(a.out).write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    for v in report["videos"]:
        print(v["video_id"], "gold", v["gold_label"], "| off", v["label_off"]["label"], v["label_off"]["deciding"],
              "| on", v["label_on"]["label"], v["label_on"]["deciding"])
        for c in v["claims"]:
            mark = "  CHANGED" if c["verdict_off"] != c["verdict_on"] else ""
            print(f"   {c['claim_id']} [{c['source']}] {c['verdict_off']} -> {c['verdict_on']}{mark}  ({c['what']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
