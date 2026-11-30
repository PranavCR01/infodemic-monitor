"""The LangGraph pipeline as an ``InferenceProvider`` (T11, issue #38; design §1, §4–§12).

``GraphProvider.classify(fusion)`` runs the full graph (claims → stance → retrieval →
rerank → verify ⇄ critic → judge → validate → review policy) on a ``FusionResult`` and
returns a ``ClassificationResult``, so it slots in where the single-call providers do.
``run(...)`` returns the same result plus what the caller needs to persist claim-level
output (the final graph state) and whether a fallback happened.

**When the graph runs (decision, context/MULTI_AGENT.md §7k).** On every video while
``USE_GRAPH_PIPELINE`` is on. Not only below a confidence threshold: today's confidence
is the single call's own, uncalibrated number (§11), and gating on it would make the
single call — the thing the graph exists to replace — decide which videos get evidence.

**Fallback.** The single-call provider answers instead, and the outcome records why,
when the graph:

- raises (``graph_error:<Type>``),
- runs past ``timeout_seconds`` (``timeout``; checked between graph steps, so a step
  in flight finishes first; each provider call has its own timeout),
- ends without a ``final_result`` (``no_result``),
- could not reach the claim extractor's model (``extraction_unavailable``): "no
  claims" would otherwise be published as "no checkable health claims",
- extracted claims but every later model call failed (``models_unavailable``).

A graph that ran and *abstained* (CANNOT_RECOGNIZE, insufficient evidence, review) is
not a failure and is never replaced by the single call: abstention is the designed
answer to uncertainty (§1 "Scientific uncertainty: abstain").

**Resume.** The run's thread is the job ID. If the checkpointer already holds an
unfinished run for the job (a worker died), it is resumed; a finished run is reused
without re-running anything (Celery may deliver the task twice, §1).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from app.core.graph import routing as r
from app.core.graph.builder import compile_graph, run_config
from app.core.graph.checkpoint import check_resumable, memory_checkpointer
from app.core.graph.claims import extraction_unavailable, make_extract_claims
from app.core.graph.critic import make_critique_verification
from app.core.graph.judge import make_judge_classification, to_classification_result
from app.core.graph.nodes import NodeFn
from app.core.graph.retrieval_nodes import make_retrieval_nodes
from app.core.graph.routing import DEFAULT_BUDGETS, Budgets
from app.core.graph.stance import make_analyze_stance
from app.core.graph.state import OcrSegment, PipelineState, ScreenDocument, TranscriptSegment, initial_state
from app.core.graph.verifier import make_verify_claims
from app.core.inference.classifier import InferenceProvider
from app.core.pipeline_options import PipelineOptions, load_pipeline_options, wrap_extract_node
from app.core.progress import report_node
from app.core.schemas.pipeline import ClassificationResult, FusionResult

PROVIDER_NAME = "langgraph"

# Speech rate used to estimate timing when the fusion has no Whisper segments (the
# single-call fusion keeps only text). ~15 characters a second ≈ 150 words a minute.
_EST_CHARS_PER_SECOND = 15.0
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


class GraphTimeout(RuntimeError):
    pass


@dataclass
class GraphOutcome:
    """What one ``GraphProvider.run`` produced."""

    classification: ClassificationResult
    pipeline: str                                  # "graph" | "graph_fallback"
    state: Optional[dict] = None                   # final graph state (also on most fallbacks)
    fallback_reason: Optional[str] = None
    model_calls: list = field(default_factory=list)  # CallRecords from this run
    resumed: bool = False
    timing_estimated: bool = False
    # T36: the provider's traceable version and the routing it names (see
    # app.core.routing.version). The stored version comes from the run's state when
    # there is one, so a run resumed from a checkpoint keeps the version it began with.
    pipeline_version: Optional[str] = None
    routing_snapshot: Optional[dict] = None

    @property
    def fallback_used(self) -> bool:
        return self.pipeline == "graph_fallback"

    @property
    def requires_human_review(self) -> bool:
        return bool(not self.fallback_used and self.state and self.state.get("requires_human_review"))


# ------------------------------------------------------------- fusion → state


def segments_from_fusion(fusion: FusionResult) -> tuple[list[TranscriptSegment], list[OcrSegment], bool]:
    """Transcript and caption pieces for the graph.

    Uses Whisper's timed segments when the fusion kept them
    (``metadata["transcript_segments"]``, the graph path's ``fuse(keep_segments=True)``).
    Otherwise the transcript is split into sentences with timing estimated from text
    length; the third value says so (recorded on the outcome as ``timing_estimated``;
    the §10 timestamp check then has no video length to compare with). Captions (``visual_text``, one per line) get the same treatment.
    """
    raw = (fusion.metadata or {}).get("transcript_segments")
    estimated = False
    transcript: list[TranscriptSegment] = []
    if raw:
        for i, s in enumerate(raw, start=1):
            text = str(s.get("text", "")).strip()
            if not text:
                continue
            start = max(0.0, float(s.get("start", 0.0)))
            end = max(start, float(s.get("end", start)))
            transcript.append(TranscriptSegment(segment_id=f"t{len(transcript) + 1}", start=start, end=end, text=text))
    elif fusion.transcript.strip():
        estimated = True
        t = 0.0
        for sentence in _SENTENCE.split(fusion.transcript.strip()):
            sentence = sentence.strip()
            if not sentence:
                continue
            dur = max(1.0, len(sentence) / _EST_CHARS_PER_SECOND)
            transcript.append(TranscriptSegment(
                segment_id=f"t{len(transcript) + 1}", start=round(t, 2), end=round(t + dur, 2), text=sentence))
            t += dur
    ocr: list[OcrSegment] = []
    timed = (fusion.metadata or {}).get("ocr_segments")
    lines = [l.strip() for l in (fusion.visual_text or "").splitlines() if l.strip()]
    if timed:
        # Vision OCR (app.core.extraction.vision_ocr) keeps each caption's time span.
        for s in timed:
            text = str(s.get("text", "")).strip()
            if text:
                start = max(0.0, float(s.get("start", 0.0)))
                ocr.append(OcrSegment(segment_id=f"o{len(ocr) + 1}", start=start,
                                      end=max(start, float(s.get("end", start))), text=text, confidence=1.0))
    elif lines:
        estimated = True
        end = max((s.end for s in transcript), default=float(len(lines)))
        for line in dict.fromkeys(lines):
            ocr.append(OcrSegment(segment_id=f"o{len(ocr) + 1}", start=0.0, end=end, text=line, confidence=1.0))
    return transcript, ocr, estimated


def screen_documents_from_fusion(fusion: FusionResult) -> list[ScreenDocument]:
    """Documents and charts the vision OCR saw (T68, ``metadata["ocr_documents"]``),
    as notes; empty when OCR is off or saw none."""
    out: list[ScreenDocument] = []
    for d in (fusion.metadata or {}).get("ocr_documents") or []:
        note = " ".join(str(d.get("note", "")).split())
        if note:
            start = max(0.0, float(d.get("start", 0.0)))
            out.append(ScreenDocument(start=start, end=max(start, float(d.get("end", start))), note=note[:200]))
    return out


def fusion_nodes(transcript: list[TranscriptSegment], ocr: list[OcrSegment],
                 documents: Optional[list[ScreenDocument]] = None) -> dict[str, NodeFn]:
    """``transcribe_audio`` / ``extract_ocr`` that hand the graph the pieces the worker
    already extracted (the single-call path's ``MultimodalFusion``), so the media is
    transcribed once whichever path runs. ``screen_documents`` is written only when
    there are some, so a run without them has the same state as before T68."""
    def transcribe_audio(state: PipelineState) -> dict:
        return {"transcript_segments": list(transcript)}

    def extract_ocr(state: PipelineState) -> dict:
        if documents:
            return {"ocr_segments": list(ocr), "screen_documents": list(documents)}
        return {"ocr_segments": list(ocr)}

    return {r.TRANSCRIBE_AUDIO: transcribe_audio, r.EXTRACT_OCR: extract_ocr}


def retrieval_helpers(caller: Any, retriever: Any, references: Any, options: PipelineOptions):
    """The T50 retrieval helpers this deployment can use (§6, §13): a query planner with
    the search assistant and translator, and the find-the-study step. Each one is on
    only when ``config/pipeline.yaml`` allows it and ``config/routing.yaml`` routes its
    step; otherwise that part of retrieval runs on rules alone."""
    from app.core.retrieval.assist import (
        PLAN_SEARCH_STEP, TRANSLATE_STEP, ModelSearchAssistant, ModelTranslator, has_route,
    )
    from app.core.retrieval.crossref import CrossrefClient
    from app.core.retrieval.find_study import FIND_STUDY_STEP, FindStudyStep, StudyVerifier, WebStudyFinder
    from app.core.retrieval.planning import QueryPlanner

    opts = options.retrieval
    assistant = ModelSearchAssistant(caller) if opts.search_assistant and has_route(caller, PLAN_SEARCH_STEP) else None
    translator = ModelTranslator(caller) if opts.translate_claims and has_route(caller, TRANSLATE_STEP) else None
    planner = QueryPlanner(assistant=assistant, translator=translator)
    find_study = None
    client = getattr(retriever, "client", None)
    if opts.find_study and has_route(caller, FIND_STUDY_STEP) and client is not None:
        crossref = CrossrefClient() if opts.crossref else None
        snapshots = getattr(references, "snapshots", None)
        find_study = FindStudyStep(WebStudyFinder(caller), StudyVerifier(client, crossref, snapshots))
    return planner, find_study


def retrieval_v4_helpers(caller: Any, retriever: Any) -> dict:
    """T84 (``routing.RETRIEVAL_V4`` on only): the ``search_assist`` query writer and the Europe
    PMC searcher. The writer runs on a router over the same clients and call records as
    ``caller`` (so its cost is counted with the video's), with ``search_assist`` routed from
    ``switch_routes.RETRIEVAL_V4`` in routing.yaml. Either part is None when it can't be built
    (no route, a caller that isn't a router, a retriever without a PubMed client); v4 then
    runs without it."""
    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval.europepmc import EuropePmcClient, EuropePmcSearcher
    from app.core.routing.router import ModelRouter

    writer = None
    route = qv4.switch_route()
    cfg, clients = getattr(caller, "config", None), getattr(caller, "clients", None)
    if route is not None and cfg is not None and isinstance(clients, dict):
        sub = ModelRouter(qv4.with_route(cfg, route), clients)
        if isinstance(getattr(caller, "records", None), list):
            sub.records = caller.records
        writer = qv4.ModelQueryWriter(sub)
    epmc = EuropePmcSearcher(EuropePmcClient(), retriever) if getattr(retriever, "client", None) is not None else None
    return {"query_writer": writer, "europepmc": epmc}


def rerank_llm_helpers(caller: Any) -> dict:
    """T85 (``routing.RERANK_LLM`` on only): the ``rerank_llm`` record judge, on a router over the
    same clients and call records as ``caller`` (so its cost is counted with the video's), routed
    from ``switch_routes.RERANK_LLM`` in routing.yaml. None when it can't be built; the claim then
    keeps the lexical result."""
    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval import rerank_llm as rl
    from app.core.routing.router import ModelRouter

    route = rl.switch_route()
    cfg, clients = getattr(caller, "config", None), getattr(caller, "clients", None)
    if route is None or cfg is None or not isinstance(clients, dict):
        return {"record_judge": None}
    sub = ModelRouter(qv4.with_route(cfg, route, rl.STEP), clients)
    if isinstance(getattr(caller, "records", None), list):
        sub.records = caller.records
    return {"record_judge": rl.RecordJudge(sub)}


def build_nodes(caller: Any, retriever: Any, *, budgets: Budgets = DEFAULT_BUDGETS,
                library: Any = None, references: Any = None,
                pipeline_options: Optional[PipelineOptions] = None) -> dict[str, NodeFn]:
    """The real nodes for the model-calling and retrieval steps. Fusion, validation,
    the review policy and the judge's rules are deterministic and already the default
    graph's; load_artifacts / human_review / persist_result stay reference-only (the
    worker persists, see ``app.services.pipeline_result_service``).

    ``pipeline_options`` (default: ``config/pipeline.yaml``) decides what extraction is
    given; with ``extraction.use_ocr: false`` its node sees the transcript alone (T43)."""
    options = pipeline_options if pipeline_options is not None else load_pipeline_options()
    planner, find_study = retrieval_helpers(caller, retriever, references, options)
    return {
        r.EXTRACT_CLAIMS: wrap_extract_node(make_extract_claims(caller), options),
        r.ANALYZE_STANCE: make_analyze_stance(caller),
        **make_retrieval_nodes(retriever, planner=planner, budgets=budgets, library=library,
                               references=references, find_study=find_study,
                               **(retrieval_v4_helpers(caller, retriever) if r.RETRIEVAL_V4 else {}),
                               **(rerank_llm_helpers(caller) if r.RERANK_LLM else {})),
        r.VERIFY_CLAIMS: make_verify_claims(caller, budgets=budgets),
        r.CRITIQUE_VERIFICATION: make_critique_verification(caller, budgets=budgets),
        r.JUDGE_CLASSIFICATION: make_judge_classification(caller, budgets=budgets),
    }


# ------------------------------------------------------------------ provider


class GraphProvider:
    """``InferenceProvider`` backed by the LangGraph pipeline, with a single-call fallback."""

    def __init__(
        self,
        *,
        caller: Any,
        retriever: Any,
        fallback: InferenceProvider,
        checkpointer: Any = None,
        budgets: Budgets = DEFAULT_BUDGETS,
        library: Any = None,
        references: Any = None,
        timeout_seconds: float = 900.0,
        pipeline_version: str = "graph_v1",
        routing_snapshot: Optional[dict] = None,
        clock: Callable[[], float] = time.monotonic,
        node_overrides: Optional[Mapping[str, NodeFn]] = None,
        pipeline_options: Optional[PipelineOptions] = None,
    ):
        self.caller = caller
        self.retriever = retriever
        self.fallback = fallback
        self.checkpointer = checkpointer if checkpointer is not None else memory_checkpointer()
        self.budgets = budgets
        self.library = library
        self.references = references
        self.timeout_seconds = timeout_seconds
        self.pipeline_version = pipeline_version
        self.routing_snapshot = routing_snapshot
        self._clock = clock
        self._overrides = dict(node_overrides or {})
        # Built once, so a bad routing config or a missing prompt file fails at start-up.
        self._nodes = build_nodes(caller, retriever, budgets=budgets, library=library, references=references,
                                  pipeline_options=pipeline_options)

    # InferenceProvider -------------------------------------------------------

    def classify(self, fusion: FusionResult) -> ClassificationResult:
        return self.run(fusion).classification

    # Full run ----------------------------------------------------------------

    def _records(self) -> list:
        return list(getattr(self.caller, "records", None) or [])

    def _model_label(self) -> str:
        cfg = getattr(self.caller, "config", None)
        version = getattr(cfg, "version", None)
        base = self.pipeline_version.split("+", 1)[0]  # model_used keeps its pre-T36 form
        return f"{base}/{version}" if version else base

    def run(self, fusion: FusionResult, *, job_id: Optional[str] = None,
            video_id: Optional[str] = None, media_uri: Optional[str] = None,
            video_duration_seconds: Optional[float] = None) -> GraphOutcome:
        job_id = job_id or f"adhoc-{time.time_ns()}"
        start = self._clock()
        calls_before = len(self._records())
        transcript, ocr, estimated = segments_from_fusion(fusion)
        state: Optional[dict] = None
        resumed = False
        try:
            graph = compile_graph(
                {**self._nodes, **fusion_nodes(transcript, ocr, screen_documents_from_fusion(fusion)),
                 **self._overrides},
                checkpointer=self.checkpointer, budgets=self.budgets,
            )
            config = run_config(job_id, self.budgets)
            check_resumable(graph, config)
            snapshot = graph.get_state(config)
            if snapshot and snapshot.values and not snapshot.next:
                state = dict(snapshot.values)          # finished earlier: reuse, don't re-run
                resumed = True
            else:
                if snapshot and snapshot.values and snapshot.next:
                    inp, resumed = None, True          # unfinished: resume from the checkpoint
                else:
                    inp = initial_state(
                        job_id=job_id, video_id=video_id or job_id,
                        media_uri=media_uri or f"fusion://{job_id}",
                        pipeline_version=self.pipeline_version,
                        video_duration_seconds=video_duration_seconds,
                    )
                deadline = start + self.timeout_seconds
                # "tasks" mode yields each node as it starts (in this thread), so the
                # stepper can show it (T28); the final state is read below either way.
                for chunk in graph.stream(inp, config, stream_mode="tasks"):
                    if isinstance(chunk, dict) and "result" not in chunk and chunk.get("name"):
                        report_node(chunk["name"])
                    if self._clock() > deadline:
                        raise GraphTimeout(f"graph run exceeded {self.timeout_seconds:.0f}s")
                state = dict(graph.get_state(config).values)
        except GraphTimeout:
            return self._fall_back(fusion, "timeout", state, calls_before, resumed, estimated)
        except Exception as exc:  # noqa: BLE001 - any graph failure falls back
            return self._fall_back(fusion, f"graph_error:{type(exc).__name__}: {exc}"[:500], state,
                                   calls_before, resumed, estimated)

        reason = self._failure_reason(state, calls_before)
        if reason:
            return self._fall_back(fusion, reason, state, calls_before, resumed, estimated)
        latency = int(round((self._clock() - start) * 1000))
        classification = to_classification_result(
            state, latency_ms=latency, provider=PROVIDER_NAME, model_used=self._model_label())
        return GraphOutcome(
            classification=classification, pipeline="graph", state=state,
            model_calls=self._records()[calls_before:], resumed=resumed, timing_estimated=estimated,
            pipeline_version=self.pipeline_version, routing_snapshot=self.routing_snapshot,
        )

    def _failure_reason(self, state: Optional[dict], calls_before: int) -> Optional[str]:
        if not state or state.get("final_result") is None:
            return "no_result"
        if extraction_unavailable(state.get("errors") or []):
            return "extraction_unavailable"
        # Claims were extracted but every later model call failed (stance, verifier,
        # critic, explanation): the abstention that follows would be an outage, not a
        # finding about the evidence.
        calls = [c for c in self._records()[calls_before:] if getattr(c, "step", None) != "extract_claims"]
        if calls and all(getattr(c, "error", None) for c in calls):
            return "models_unavailable"
        return None

    def _fall_back(self, fusion: FusionResult, reason: str, state: Optional[dict], calls_before: int,
                   resumed: bool, estimated: bool) -> GraphOutcome:
        # The single call's own errors (InferenceProviderError) propagate: with both
        # paths down the job fails as it does today.
        classification = self.fallback.classify(fusion)
        return GraphOutcome(
            classification=classification, pipeline="graph_fallback", state=state,
            fallback_reason=reason, model_calls=self._records()[calls_before:], resumed=resumed,
            timing_estimated=estimated,
            pipeline_version=self.pipeline_version, routing_snapshot=self.routing_snapshot,
        )


def shared_query_cache(settings: Any) -> Any:
    """The Redis query cache the retrieval MCP server uses (T13, same ``retrieval:``
    prefix), when ``GRAPH_SHARED_RETRIEVAL`` is on and ``REDIS_URL`` is set (the worker
    already needs Redis as its Celery broker). Cache errors are swallowed by
    ``RedisQueryCache``, so a Redis outage only costs extra NCBI calls. ``None`` = the
    retriever's in-memory cache, as before.

    T13's shared NCBI token bucket is *not* wired: it lives in ``app.mcp_server.quota``
    and ``app.core`` must not import the MCP server (T13's test). Moving the bucket into
    ``app.core.retrieval`` is left for a person (context/MULTI_AGENT.md §7m).
    """
    if not (getattr(settings, "GRAPH_SHARED_RETRIEVAL", False) and getattr(settings, "REDIS_URL", "")):
        return None
    import redis

    from app.core.retrieval.cache import RedisQueryCache

    return RedisQueryCache(redis.Redis.from_url(settings.REDIS_URL))


def reference_searcher(settings: Any, cache: Any = None) -> Any:
    """Authoritative references for facts of record (§6, T17), or ``None`` while
    ``USE_REFERENCE_SOURCES`` is off (the default): claims are then still tagged with a
    ``claim_kind`` but every claim is retrieved from PubMed only, as before T17.
    Snapshots go to the ``reference_snapshots`` table (migration 0009). Pages whose
    publisher blocks scripted requests are read from the committed stored-snapshot
    archive (``data/reference_snapshots``, T19), never requested."""
    if not getattr(settings, "USE_REFERENCE_SOURCES", False):
        return None
    from app.core.retrieval.pubmed import shared_rate_limiter
    from app.core.retrieval.references import ReferenceSearcher, SqlSnapshotStore, load_reference_config
    from app.db.session import SessionLocal

    return ReferenceSearcher(
        load_reference_config(), snapshots=SqlSnapshotStore(SessionLocal), cache=cache,
        rate_limiter=shared_rate_limiter(bool(getattr(settings, "NCBI_API_KEY", ""))),
        api_key=getattr(settings, "NCBI_API_KEY", "") or "",
    )


def apply_label_policy(routing: Any) -> dict:
    """T75: set the label-rule switches from ``routing.label_policy`` (``config/routing.yaml``)
    and check the prompts that policy needs. A policy whose prompts are not routed is a
    configuration error at start-up, not a mid-run surprise. Returns the switches set."""
    from app.core.graph import routing as rt

    name = getattr(routing, "label_policy", rt.DEFAULT_LABEL_POLICY)
    problems = rt.check_label_policy_prompts(name, {k: v.prompt for k, v in routing.steps.items()})
    if problems:
        raise ValueError("label_policy prompts not routed: " + "; ".join(problems))
    return rt.apply_label_policy(name)


def build_graph_provider(settings: Any = None, *, checkpointer: Any = None) -> GraphProvider:
    """The production wiring, from settings: routed models (``config/routing.yaml``)
    through real provider clients, PubMed through the guarded client, the single-call
    provider as the fallback. Only called when ``USE_GRAPH_PIPELINE`` is on."""
    if settings is None:
        from app.core.config import settings
    from app.core.inference import get_provider
    from app.core.retrieval.pubmed import PubMedClient
    from app.core.retrieval.retriever import EvidenceRetriever
    from app.core.routing.clients import default_clients
    from app.core.routing.config import load_routing
    from app.core.routing.router import ModelRouter
    from app.core.routing.version import analysis_version, routing_snapshot

    routing = load_routing()
    apply_label_policy(routing)  # T75: label_policy in routing.yaml sets every label-rule switch
    router = ModelRouter(routing, default_clients(
        anthropic_api_key=settings.ANTHROPIC_API_KEY, openai_api_key=settings.OPENAI_API_KEY,
        timeout=settings.GRAPH_MODEL_TIMEOUT_SECONDS,
    ))
    cache = shared_query_cache(settings)
    retriever = EvidenceRetriever(
        PubMedClient(api_key=settings.NCBI_API_KEY, email=settings.NCBI_EMAIL),
        cache,
        max_results=settings.RETRIEVAL_MAX_RESULTS_PER_QUERY,
    )
    return GraphProvider(
        caller=router, retriever=retriever, fallback=get_provider(), checkpointer=checkpointer,
        references=reference_searcher(settings, cache),
        timeout_seconds=settings.GRAPH_TIMEOUT_SECONDS,
        # T36: graph_v1+<short git sha>+p<routing hash>; the sha from RAILWAY_GIT_COMMIT_SHA
        # or GIT_SHA, else "unknown".
        pipeline_version=analysis_version(settings.GRAPH_PIPELINE_VERSION, routing),
        routing_snapshot=routing_snapshot(routing),
    )
