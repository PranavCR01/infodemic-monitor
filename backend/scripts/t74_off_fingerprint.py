"""T74 (gate): with ``routing.VERIFY_V5`` off, output is byte-identical to before T74.

T70's fingerprint harness (``t70_off_fingerprint.py``) unchanged: a full mocked graph run (no
network, scripted models, recorded PubMed fixtures) on the test suite's two-claim sample and
on the v135 008c97a3 production transcript, fingerprinting every model request, the final
state, the classification, what persistence writes and the result API's claim views.

This wrapper also asserts the T74 switch is off and adds one fingerprint T74 can change: the
full ``GET /jobs/{id}/result`` response model (``JobResultResponse``) built from the same
persisted rows. Run it here and with ``FP_BACKEND`` pointing at a checkout of the base
(origin/langgraph-build before T74) and compare.

    python scripts/t74_off_fingerprint.py            # from backend/
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = Path(os.environ.get("FP_BACKEND") or HERE.parent)
spec = importlib.util.spec_from_file_location("t70fp", HERE / "t70_off_fingerprint.py")
t70 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t70)  # sets sys.path to BACKEND (FP_BACKEND honoured)


def job_result_sha(name, fusion) -> str:
    """The full result response for one mocked run, through the same persistence."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.tests.test_graph_integration as gi
    from app.db.base import Base
    import app.db.models  # noqa: F401
    from app.db.models.job import Job, JobStatus
    from app.db.models.result import Result
    from app.db.models.video import Video
    from app.services import pipeline_result_service as prs
    from app.services import result_view_service as rvs

    outcome = gi.make_provider(gi.ScriptedClient()).run(fusion, job_id=f"job-{name}", video_id="vid-1")
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Video(id="vid-1", filename="v.mp4", file_path="/tmp/v.mp4", file_size=1))
    job = Job(id="job-1", video_id="vid-1", status=JobStatus.STARTED)
    db.add(job)
    db.commit()
    prs.persist_outcome(db, "job-1", fusion, outcome)
    view = rvs.job_result(db, db.get(Job, "job-1"), db.query(Result).one())
    data = view.model_dump(mode="json")
    for k in ("submitted_at", "created_at", "routing_snapshot", "pipeline_version", "latency_ms"):
        data.pop(k, None)
    return t70.sha(data)


def main() -> int:
    import app.tests.test_graph_integration as gi
    from app.core.graph import routing as r

    assert not getattr(r, "VERIFY_V5", False), "run with the switch off"
    assert not getattr(r, "CLAIM_CONTEXT", False), "run with the switch off"
    out = {"sample": t70.run_one("sample", gi.fusion()), "v135_008c97a3": t70.run_one("v135", t70.v135_fusion())}
    out["sample"]["job_result"] = job_result_sha("sample", gi.fusion())
    out["v135_008c97a3"]["job_result"] = job_result_sha("v135", t70.v135_fusion())
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
