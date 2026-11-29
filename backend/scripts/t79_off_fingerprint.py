"""T79 (gate): with ``routing.OCR_QUOTE_MATCH`` and ``routing.VERIFY_V6`` off, output is
byte-identical to before T79.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout
of the base (origin/langgraph-build) and compare; it uses only APIs that exist in both.

1. T75's harness unchanged (``t75_off_fingerprint.py``: full mocked graph runs on the sample
   and the v135 production transcript, every model request, state, classification,
   persistence, result API; judge replays on T66 states and golden tune claims; routing hashes).
2. Validation (all §10 checks, the quote check included) on every stored TUNE state of T66
   and T78 with its segments rebuilt from the tune transcripts (as
   ``t79_quote_revalidation.py`` does): the issue strings, per video.
3. The verifier with ``VERIFY_V5`` on (label_policy v2's verifier, which T79 extends): the
   request body and the result for hand-written replies on synthetic claims, so the v5 path is
   shown unchanged with VERIFY_V6 off.

    python scripts/t79_off_fingerprint.py                     # from backend/
    FP_BACKEND=/path/to/base/backend python scripts/t79_off_fingerprint.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t75 = _load("t75fp", HERE / "t75_off_fingerprint.py")  # sets sys.path to FP_BACKEND when given
sha = t75.t70.sha


def validation_fingerprints() -> dict:
    t79 = _load("t79qr", HERE / "t79_quote_revalidation.py")
    from app.core.graph import validation as val

    tune = t79.tune_ids()
    per = {}
    for run, rec in t79.stored_runs("origin/eval/T78", tune):
        state = t79.rebuilt_state(rec)
        per[f"{run}/{rec['video_id']}"] = [str(i) for i in val.validate(state)]
    return {"videos": len(per), "issues": sum(len(v) for v in per.values()), "sha": sha(per)}


def verifier_v5_fingerprints() -> dict:
    from app.core.graph import routing as r
    from app.core.graph import verifier as vf
    from app.core.graph.stance import load_prompt
    from app.core.graph.state import EvidenceRecord, GraphClaim

    assert not getattr(r, "VERIFY_V6", False)
    old = r.VERIFY_V5
    r.VERIFY_V5 = True
    try:
        evidence = [EvidenceRecord(evidence_id=f"ev_{i}", source="pubmed", title=f"paper {i}", abstract="abstract",
                                   study_type=st) for i, st in ((1, "observational"), (2, "systematic_review"))]
        claims = [GraphClaim(claim_id="c1", claim_text=t, claim_category=cat, source_segment_ids=["t1"],
                             start_seconds=0, end_seconds=2)
                  for t, cat in (("Fidgeting is a sign of a disorder", "diagnosis"),
                                 ("Sugar causes hyperactivity", "causation"))]
        replies = [
            {"verdict": "SUPPORTED", "supporting_evidence_ids": ["ev_1"], "contradicting_evidence_ids": [],
             "explanation": "Associated.", "limitations": ["no specificity study"], "raw_confidence": 0.7,
             "evidence_conflict": "none", "evidence_context": "matches"},
            {"verdict": "CONTRADICTED", "supporting_evidence_ids": [], "contradicting_evidence_ids": ["ev_2"],
             "explanation": "Trials find no effect.", "limitations": [], "raw_confidence": 0.8,
             "evidence_conflict": "none", "evidence_context": "matches"},
        ]
        out = {}
        for claim in claims:
            for i, reply in enumerate(replies):
                calls = []

                class Caller:
                    def call(self, step, input, *, system=None):
                        calls.append({"step": step, "input": input, "system": system})
                        return SimpleNamespace(output=reply, record=SimpleNamespace(model="m", prompt_version="verify_v5"))

                res, errs = vf.verify_claim(claim, evidence, Caller(), load_prompt("verify_v5"), "verify_v5", v5=True)
                out[f"{claim.claim_category}/{i}"] = {"request": sha(calls), "result": sha(res.model_dump(mode="json")),
                                                     "errors": sha([e.model_dump(mode="json") for e in errs])}
        return {"cases": len(out), "sha": sha(out)}
    finally:
        r.VERIFY_V5 = old


def main() -> int:
    from app.core.graph import routing as r

    assert not getattr(r, "OCR_QUOTE_MATCH", False) and not getattr(r, "VERIFY_V6", False), "run with T79 off"
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        t75.main()
    import app.core.graph.validation as v
    print(f"code under test: {v.__file__}", file=sys.stderr)
    out = {"t75_harness": json.loads(buf.getvalue()), "validation_tune_states": validation_fingerprints(),
           "verifier_v5": verifier_v5_fingerprints()}
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
