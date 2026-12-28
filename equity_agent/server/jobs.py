"""Background jobs: each one runs the CLI in a subprocess, so exit codes and outputs are exactly the CLI's.

Rules (docs: README "Tool server"):

* Each bearer token gets an isolated workspace ``<output>/<token_id>/`` (with its own ``history/`` and ``.jobs/``),
  while sharing the Screener HTTP cache.
* One job per ``(token_id, ticker)`` at a time. A start for a ticker that already has a queued or running job for
  that token returns that job.
* A draft start returns the token's last finished draft when it is younger than ``draft_ttl`` and its research pack is
  still on disk, unless ``refresh`` is asked for.
* Every state change is written to ``<output>/<token_id>/.jobs/<job id>.json`` (atomic replace). At start-up the files
  are read back across all token workspaces (plus legacy ``<output>/.jobs/``); a job found queued or running was cut
  off by the restart and is marked failed / interrupted.
* ``max_parallel`` jobs run at once (default 1), the rest wait in the queue.

Standard library only; the ``mcp`` package is not needed here.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from .config import ServerConfig
from .security import (DEFAULT_TOKEN_ID, TOKEN_ID_RE, RateLimiter, SecurityError, check_batch_tickers,
                       check_filing_urls, check_fresh_hours, confine, normalise_ticker, normalise_token_id,
                       sanitize_error_message, token_workspace)

QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
ACTIVE = (QUEUED, RUNNING)
DRAFT, RENDER, BATCH = "draft", "render", "batch"
BATCH_TICKER = "_BATCH"

# CLI exit code -> machine-readable error code (the CLI contract; see generate_equity_report.py)
EXIT_CODES = {
    0: "ok",
    1: "engine_error",
    2: "symbol_not_found",
    3: "company_type_not_supported",
    4: "data_validation_failed",
    5: "network_failure",
    6: "inputs_invalid",
}
LOG_TAIL_CHARS = 4000
TIMED_OUT = -999  # runner result for a job stopped on timeout (not a real exit code)
KEEP_JOBS = 500  # finished job files kept on disk (oldest pruned at start-up)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def error_code(exit_code: Optional[int]) -> str:
    return EXIT_CODES.get(exit_code, "engine_error")


@dataclass
class Job:
    id: str
    kind: str  # draft | render
    ticker: str
    status: str = QUEUED
    refresh: bool = False
    created_at: str = field(default_factory=now_iso)
    created_ts: float = field(default_factory=time.time)
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    finished_ts: Optional[float] = None
    exit_code: Optional[int] = None
    error: Optional[dict] = None  # {"code", "exit_code", "type", "message"}
    interrupted: bool = False
    has_analyst_inputs: bool = False  # render jobs
    report_stage: Optional[str] = None  # from summary.json / coverage.json when the job finished: draft | final
    log_tail: str = ""  # end of the CLI's stderr / stdout
    token_id: Optional[str] = None  # which token started the job (a hash label, never the token)
    filing_urls: List[str] = field(default_factory=list)  # draft jobs with --fetch-filing
    tickers: List[str] = field(default_factory=list)  # batch jobs
    refresh_if_new_results: bool = False  # batch jobs
    fresh_hours: float = 24.0  # batch jobs
    pptx: bool = False  # draft and render jobs: --pptx (pitch deck)
    sector_report: bool = False  # batch jobs: --sector-report

    @property
    def step(self) -> str:
        return self.kind

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        names = cls.__dataclass_fields__  # ignore keys written by a newer version
        return cls(**{k: v for k, v in data.items() if k in names})

    def public(self, queue_position: Optional[int] = None) -> dict:
        """What a tool returns about the job."""
        if self.status != QUEUED:
            pos = None
        elif queue_position is not None:
            pos = queue_position
        else:
            fn = getattr(self, "_queue_position_fn", None)
            pos = fn(self.id) if fn is not None else 1
        out = {"job_id": self.id, "kind": self.kind, "ticker": self.ticker, "status": self.status,
               "queue_position": pos,
               "created_at": self.created_at, "started_at": self.started_at, "finished_at": self.finished_at,
               "exit_code": self.exit_code, "error": self.error, "interrupted": self.interrupted,
               "report_stage": self.report_stage}
        if self.kind == DRAFT:
            out["refresh"] = self.refresh
            if self.filing_urls:
                out["filing_urls"] = list(self.filing_urls)
            out["pptx"] = self.pptx
        elif self.kind == BATCH:
            out["tickers"] = list(self.tickers)
            out["refresh"] = self.refresh
            out["refresh_if_new_results"] = self.refresh_if_new_results
            out["fresh_hours"] = self.fresh_hours
            out["sector_report"] = self.sector_report
        else:
            out["has_analyst_inputs"] = self.has_analyst_inputs
            out["pptx"] = self.pptx
        return out


# A runner executes one job and returns (exit code, combined log tail). The default runs the CLI.
Runner = Callable[[Job, List[str], Dict[str, str], "JobManager"], Tuple[int, str]]


class JobManager:
    def __init__(self, cfg: ServerConfig, runner: Optional[Runner] = None,
                 limiter: Optional[RateLimiter] = None):
        self.cfg = cfg
        self.out = Path(cfg.output_dir).resolve()
        self.cache = Path(cfg.cache_dir).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.limiter = limiter or RateLimiter(cfg.rate_limit, cfg.rate_window)
        self.max_queued_per_token = int(cfg.max_queued_per_token)
        self.max_queued = int(cfg.max_queued)
        self._runner = runner or _run_cli
        self._lock = threading.RLock()
        self._jobs: Dict[str, Job] = {}
        self._procs: Dict[str, subprocess.Popen] = {}
        self._closed = False
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(cfg.max_parallel)), thread_name_prefix="equity-job")
        self._load()

    # ------------------------------------------------------------------ #
    # workspaces and persistence
    # ------------------------------------------------------------------ #
    def workspace(self, token_id: Optional[str] = DEFAULT_TOKEN_ID) -> Path:
        return token_workspace(self.out, token_id)

    def jobs_dir(self, token_id: Optional[str] = DEFAULT_TOKEN_ID) -> Path:
        d = confine(self.workspace(token_id), ".jobs")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def dir(self) -> Path:
        """Default token's ``.jobs`` folder (kept for unit-test callers without an explicit ``token_id``)."""
        return self.jobs_dir(DEFAULT_TOKEN_ID)

    def _path(self, job: Job) -> Path:
        normal = confine(self.jobs_dir(job.token_id), f"{job.id}.json")
        legacy_dir = self.out / ".jobs"
        if not legacy_dir.is_symlink() and legacy_dir.is_dir():
            legacy = confine(self.out, ".jobs", f"{job.id}.json")
            if legacy.is_file() and not normal.is_file():
                return legacy
        return normal

    def _input_path(self, job: Job, which: str) -> Path:
        return confine(self.jobs_dir(job.token_id), f"{job.id}.{which}.json")

    def _save(self, job: Job) -> None:
        path = self._path(job)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(job), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _load(self) -> None:
        by_id: Dict[str, Job] = {}
        # 1. Legacy <output>/.jobs/*.json (loaded first so per-token files take precedence if both exist)
        legacy_dir = self.out / ".jobs"
        if not legacy_dir.is_symlink() and legacy_dir.is_dir():
            for path in sorted(legacy_dir.glob("*.json")):
                if path.name.count(".") != 1 or path.is_symlink():
                    continue
                try:
                    job = Job.from_dict(json.loads(path.read_text(encoding="utf-8")))
                    job.token_id = normalise_token_id(job.token_id)
                except (OSError, ValueError, TypeError, SecurityError):
                    continue  # an unreadable state file must not stop the server
                by_id[job.id] = job
        # 2. Per-token <output>/<token_id>/.jobs/*.json
        for child in sorted(self.out.iterdir()):
            if child.is_symlink() or not child.is_dir():
                continue
            if not TOKEN_ID_RE.fullmatch(child.name) or child.name == "history":
                continue
            sub = child / ".jobs"
            if sub.is_symlink() or not sub.is_dir():
                continue
            for path in sorted(sub.glob("*.json")):
                if path.name.count(".") != 1 or path.is_symlink():
                    continue
                try:
                    job = Job.from_dict(json.loads(path.read_text(encoding="utf-8")))
                    tid = normalise_token_id(job.token_id) if job.token_id else child.name
                    if tid != child.name:
                        continue
                    job.token_id = tid
                except (OSError, ValueError, TypeError, SecurityError):
                    continue
                by_id[job.id] = job
        jobs = sorted(by_id.values(), key=lambda j: j.created_ts)
        for job in jobs[:-KEEP_JOBS] if len(jobs) > KEEP_JOBS else []:
            self._discard(job)
        for job in jobs[-KEEP_JOBS:]:
            if job.status in ACTIVE:  # the server stopped while this job was waiting or running
                job.status = FAILED
                job.interrupted = True
                job.finished_at = now_iso()
                job.finished_ts = time.time()
                job.error = {"code": "interrupted", "exit_code": None, "type": "Interrupted",
                             "message": "The server restarted before this job finished. Start it again."}
                self._drop_inputs(job)
                self._save(job)
            self._jobs[job.id] = job

    def _discard(self, job: Job) -> None:
        self._drop_inputs(job)
        try:
            self._path(job).unlink()
        except OSError:
            pass

    def _drop_inputs(self, job: Job) -> None:
        legacy_dir = self.out / ".jobs"
        has_legacy = not legacy_dir.is_symlink() and legacy_dir.is_dir()
        for which in ("narrative", "analyst_inputs"):
            try:
                self._input_path(job, which).unlink()
            except OSError:
                pass
            if has_legacy:
                try:
                    confine(self.out, ".jobs", f"{job.id}.{which}.json").unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------------ #
    # queries
    # ------------------------------------------------------------------ #
    def get(self, job_id, token_id: str = DEFAULT_TOKEN_ID) -> Optional[Job]:
        tid = normalise_token_id(token_id)
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None or job.token_id != tid:
                return None
            return job

    def status(self, job_id, token_id: str = DEFAULT_TOKEN_ID) -> Optional[dict]:
        job = self.get(job_id, token_id=token_id)
        return job.public() if job is not None else None

    def queue_position(self, job_id: str) -> Optional[int]:
        """1-based FIFO position among currently queued jobs, or None when the job is not queued."""
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None or job.status != QUEUED:
                return None
            pos = 0
            for candidate in self._jobs.values():
                if candidate.status == QUEUED:
                    pos += 1
                    if candidate.id == job.id:
                        return pos
            return None

    def jobs(self, token_id: Optional[str] = None) -> List[Job]:
        tid = normalise_token_id(token_id) if token_id is not None else None
        with self._lock:
            vals = self._jobs.values() if tid is None else (j for j in self._jobs.values() if j.token_id == tid)
            return sorted(vals, key=lambda j: j.created_ts)

    def active(self, ticker: str, token_id: str = DEFAULT_TOKEN_ID) -> Optional[Job]:
        tid = normalise_token_id(token_id)
        with self._lock:
            for job in self._jobs.values():
                if job.token_id == tid and job.ticker == ticker and job.status in ACTIVE:
                    return job
        return None

    def active_batch(self, ticker: Optional[str] = None, token_id: str = DEFAULT_TOKEN_ID) -> Optional[Job]:
        tid = normalise_token_id(token_id)
        with self._lock:
            for job in self._jobs.values():
                if job.token_id == tid and job.kind == BATCH and job.status in ACTIVE:
                    if ticker is None or ticker in job.tickers:
                        return job
        return None

    def latest_batch(self, status: Optional[str] = None, token_id: str = DEFAULT_TOKEN_ID) -> Optional[Job]:
        tid = normalise_token_id(token_id)
        with self._lock:
            found = [j for j in self._jobs.values() if j.token_id == tid and j.kind == BATCH
                     and (status is None or j.status == status)]
        return max(found, key=lambda j: j.created_ts) if found else None

    def latest(self, ticker: str, kind: Optional[str] = None, status: Optional[str] = None,
               token_id: str = DEFAULT_TOKEN_ID) -> Optional[Job]:
        tid = normalise_token_id(token_id)
        with self._lock:
            found = [j for j in self._jobs.values() if j.token_id == tid and j.ticker == ticker
                     and (kind is None or j.kind == kind) and (status is None or j.status == status)]
        return max(found, key=lambda j: j.created_ts) if found else None

    def pack_path(self, ticker: str, token_id: str = DEFAULT_TOKEN_ID) -> Path:
        return confine(self.workspace(token_id), f"{ticker}_research_pack.json")

    def fresh_draft(self, ticker: str, token_id: str = DEFAULT_TOKEN_ID) -> Optional[Job]:
        """The token's last finished draft when it is young enough and its research pack is still on disk."""
        tid = normalise_token_id(token_id)
        job = self.latest(ticker, kind=DRAFT, status=DONE, token_id=tid)
        if job is None or job.finished_ts is None:
            return None
        if time.time() - job.finished_ts > self.cfg.draft_ttl or not self.pack_path(ticker, token_id=tid).is_file():
            return None
        return job

    # ------------------------------------------------------------------ #
    # starting jobs
    # ------------------------------------------------------------------ #
    def start_draft(self, ticker: str, refresh: bool = False,
                    filing_urls: Optional[Iterable[str]] = None, pptx: bool = False,
                    token_id: str = DEFAULT_TOKEN_ID) -> Tuple[Job, str]:
        """``(job, note)``; ``note`` is '' for a new job, else why an existing job is returned. ``pptx`` adds the
        pitch deck (--pptx) and, like ``filing_urls``, always starts a new run."""
        sym = normalise_ticker(ticker)
        urls = check_filing_urls(filing_urls)
        tid = normalise_token_id(token_id)
        with self._lock:
            self._check_open()
            batch_running = self.active_batch(sym, token_id=tid)
            if batch_running is not None:
                raise SecurityError(
                    "job_already_running",
                    f"A batch job ({batch_running.id}) including {sym} is already {batch_running.status}; "
                    f"wait for it to finish.",
                    job=batch_running.public(),
                )
            running = self.active(sym, token_id=tid)
            if running is not None:
                return running, f"A {running.kind} job for {sym} is already {running.status}; no new job was started."
            if not refresh and not urls and not pptx:
                fresh = self.fresh_draft(sym, token_id=tid)
                if fresh is not None:
                    return fresh, (f"A finished draft for {sym} from {fresh.finished_at} is still fresh; pass "
                                   f"refresh=true to download new data.")
            self._check_queue(tid)
            self.limiter.hit(tid)
            self.workspace(tid).mkdir(parents=True, exist_ok=True)
            job = Job(id=uuid.uuid4().hex, kind=DRAFT, ticker=sym, refresh=bool(refresh),
                      filing_urls=urls, pptx=bool(pptx), token_id=tid)
            self._enqueue(job)
            return job, ""

    def start_render(self, ticker: str, narrative_text: str, analyst_inputs_text: Optional[str] = None,
                     pptx: bool = False, token_id: str = DEFAULT_TOKEN_ID) -> Tuple[Job, str]:
        """Queue a render with the given file CONTENTS (already size-checked JSON text)."""
        sym = normalise_ticker(ticker)
        tid = normalise_token_id(token_id)
        with self._lock:
            self._check_open()
            batch_running = self.active_batch(sym, token_id=tid)
            if batch_running is not None:
                raise SecurityError(
                    "job_already_running",
                    f"A batch job ({batch_running.id}) including {sym} is already {batch_running.status}; "
                    f"wait for it to finish before starting a render.",
                    job=batch_running.public(),
                )
            running = self.active(sym, token_id=tid)
            if running is not None:
                return running, (f"A {running.kind} job for {sym} is already {running.status}; this render was NOT "
                                 f"started. Wait for that job, then call start_render again.")
            self._check_queue(tid)
            self.limiter.hit(tid)
            self.workspace(tid).mkdir(parents=True, exist_ok=True)
            job = Job(id=uuid.uuid4().hex, kind=RENDER, ticker=sym, token_id=tid,
                      has_analyst_inputs=analyst_inputs_text is not None, pptx=bool(pptx))
            self._input_path(job, "narrative").write_text(narrative_text, encoding="utf-8")
            if analyst_inputs_text is not None:
                self._input_path(job, "analyst_inputs").write_text(analyst_inputs_text, encoding="utf-8")
            self._enqueue(job)
            return job, ""

    def start_batch(self, tickers: Iterable[str], refresh: bool = False,
                    refresh_if_new_results: bool = False, fresh_hours: float = 24.0,
                    sector_report: bool = False, token_id: str = DEFAULT_TOKEN_ID) -> Job:
        """Queue a coverage-mode batch job (1-50 tickers) for ``token_id``."""
        syms = check_batch_tickers(tickers)
        fh = check_fresh_hours(fresh_hours)
        tid = normalise_token_id(token_id)
        with self._lock:
            self._check_open()
            batch_running = self.active_batch(token_id=tid)
            if batch_running is not None:
                raise SecurityError(
                    "job_already_running",
                    f"A batch job ({batch_running.id}) is already {batch_running.status}; wait for it to finish.",
                    job=batch_running.public(),
                )
            for sym in syms:
                running = self.active(sym, token_id=tid)
                if running is not None:
                    raise SecurityError(
                        "job_already_running",
                        f"A {running.kind} job for {sym} ({running.id}) is already {running.status}; "
                        f"wait for it to finish before starting a batch containing {sym}.",
                        job=running.public(),
                    )
            self._check_queue(tid)
            self.limiter.hit(tid)
            self.workspace(tid).mkdir(parents=True, exist_ok=True)
            job = Job(
                id=uuid.uuid4().hex,
                kind=BATCH,
                ticker=BATCH_TICKER,
                tickers=syms,
                refresh=bool(refresh),
                refresh_if_new_results=bool(refresh_if_new_results),
                fresh_hours=fh,
                sector_report=bool(sector_report),
                token_id=tid,
            )
            self._enqueue(job)
            return job

    def _check_open(self) -> None:
        if self._closed:
            raise SecurityError("server_stopping", "The server is shutting down; no new jobs are accepted.")

    def _check_queue(self, tid: str) -> None:
        queued = [j for j in self._jobs.values() if j.status == QUEUED]
        token_queued = sum(1 for j in queued if j.token_id == tid)
        if token_queued >= self.max_queued_per_token:
            raise SecurityError(
                "queue_full",
                f"Per-token queue limit reached ({token_queued}/{self.max_queued_per_token} queued jobs); "
                f"wait for queued jobs to finish.",
            )
        if len(queued) >= self.max_queued:
            raise SecurityError(
                "queue_full",
                f"Server job queue is full ({len(queued)}/{self.max_queued} queued jobs); try again shortly.",
            )

    def _enqueue(self, job: Job) -> None:
        job._queue_position_fn = self.queue_position
        self._jobs[job.id] = job
        self._save(job)
        self._pool.submit(self._work, job.id)

    # ------------------------------------------------------------------ #
    # running jobs
    # ------------------------------------------------------------------ #
    def command(self, job: Job) -> List[str]:
        ws = self.workspace(job.token_id)
        if job.kind == BATCH:
            cmd = list(self.cfg.engine_cmd) + [
                "--tickers", ",".join(job.tickers),
                "--output-dir", str(ws),
                "--cache-dir", str(self.cache),
                "--fresh-hours", str(job.fresh_hours),
            ]
            if self.cfg.offline:
                cmd.append("--offline")
            if job.refresh:
                cmd.append("--refresh")
            if job.refresh_if_new_results:
                cmd.append("--refresh-if-new-results")
            if job.sector_report:
                cmd.append("--sector-report")
            return cmd
        cmd = list(self.cfg.engine_cmd) + [f"--ticker={job.ticker}", "--output-dir", str(ws),
                                           "--cache-dir", str(self.cache)]
        if self.cfg.offline:
            cmd.append("--offline")
        if job.kind == RENDER:
            cmd.append("--render")
        else:
            if job.refresh:
                cmd.append("--refresh")
            for url in job.filing_urls:
                cmd.extend(["--fetch-filing", url])
        if job.pptx:
            cmd.append("--pptx")
        return cmd

    def environment(self, token_id: str = DEFAULT_TOKEN_ID) -> Dict[str, str]:
        ws = self.workspace(token_id)
        env = dict(os.environ)
        pkg_parent = str(Path(__file__).resolve().parents[2])  # so `python -m equity_agent.cli` works from any cwd
        env["PYTHONPATH"] = os.pathsep.join([pkg_parent] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p])
        env.setdefault("MPLBACKEND", "Agg")
        env["EQUITY_AGENT_RUN_LOG_DIR"] = str(confine(ws, "history"))  # keep every write inside the token workspace
        env.pop("EQUITY_AGENT_SERVER_TOKEN", None)  # the engine has no use for the server's secret
        return env

    def _place_inputs(self, job: Job) -> None:
        """Copy the render's contents to the file names the CLI reads inside the token's workspace. The render is
        fully defined by the call: without analyst inputs, an analyst-inputs file left by an earlier render is
        removed."""
        ws = self.workspace(job.token_id)
        ws.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._input_path(job, "narrative"), confine(ws, f"{job.ticker}_narrative.json"))
        target = confine(ws, f"{job.ticker}_analyst_inputs.json")
        src = self._input_path(job, "analyst_inputs")
        if job.has_analyst_inputs:
            shutil.copyfile(src, target)
        elif target.exists():
            target.unlink()

    def _work(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if self._closed or job.status != QUEUED:
                return
            job.status = RUNNING
            job.started_at = now_iso()
            self._save(job)
        try:
            self.workspace(job.token_id).mkdir(parents=True, exist_ok=True)
            if job.kind == RENDER:
                self._place_inputs(job)
            code, log = self._runner(job, self.command(job), self.environment(job.token_id), self)
            error = None
            if code != 0:
                error = self._error_from_outputs(job, code, log)
        except Exception as exc:  # the worker itself failed (not the engine)
            code, log = 1, f"{exc.__class__.__name__}: {exc}"
            error = {"code": "engine_error", "exit_code": 1, "type": "EngineError",
                     "message": "Engine exited with code 1."}
        with self._lock:
            if job.status != RUNNING:  # shut down while running: already marked interrupted
                return
            job.exit_code = None if code == TIMED_OUT else code
            job.error = error
            job.status = DONE if code == 0 else FAILED
            job.finished_at = now_iso()
            job.finished_ts = time.time()
            job.log_tail = (log or "")[-LOG_TAIL_CHARS:]
            job.report_stage = self._report_stage(job) if code == 0 else None
            self._drop_inputs(job)
            self._save(job)

    def _summary(self, ticker: str, token_id: str = DEFAULT_TOKEN_ID) -> Optional[dict]:
        try:
            data = json.loads(confine(self.workspace(token_id), f"{ticker}_summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _coverage(self, token_id: str = DEFAULT_TOKEN_ID) -> Optional[dict]:
        try:
            data = json.loads(confine(self.workspace(token_id), "coverage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _report_stage(self, job: Job) -> Optional[str]:
        if job.kind == BATCH:
            return (self._coverage(token_id=job.token_id) or {}).get("report_stage", "draft")
        return (self._summary(job.ticker, token_id=job.token_id) or {}).get("report_stage")

    def _error_from_outputs(self, job: Job, code: int, log: str) -> dict:
        """The CLI writes summary.json with status 'error' on failure; use its sanitized message, else a generic code."""
        if code == TIMED_OUT:
            return {"code": "timeout", "exit_code": None, "type": "Timeout",
                    "message": f"The job ran longer than {self.cfg.job_timeout:.0f} s and was stopped."}
        if job.kind == BATCH:
            return {"code": error_code(code), "exit_code": code, "type": "Error",
                    "message": f"The batch exited with code {code}."}
        fallback = f"Engine exited with code {code}."
        s = self._summary(job.ticker, token_id=job.token_id) or {}
        if s.get("status") == "error" and s.get("exit_code") == code and s.get("message"):
            kind = s.get("error_type") or "Error"
            message = sanitize_error_message(
                str(s["message"]),
                self.workspace(job.token_id),
                self.out,
                self.cache,
                Path(__file__).resolve().parents[2],
                fallback=fallback,
            )
        else:
            kind, message = "Error", fallback
        return {"code": error_code(code), "exit_code": code, "type": kind, "message": message}

    # ------------------------------------------------------------------ #
    def wait(self, job_id: str, timeout: float = 600.0, poll: float = 0.05,
             token_id: Optional[str] = None) -> Job:
        """Block until the job is done or failed (tests and scripts; tools never block)."""
        end = time.time() + timeout
        while time.time() < end:
            if token_id is not None:
                job = self.get(job_id, token_id=token_id)
            else:
                with self._lock:
                    job = self._jobs.get(str(job_id))
            if job is not None and job.status not in ACTIVE:
                return job
            time.sleep(poll)
        raise TimeoutError(f"job {job_id} did not finish in {timeout} s")

    def shutdown(self) -> None:
        """Stop accepting jobs, stop running ones and mark every unfinished job failed / interrupted."""
        with self._lock:
            self._closed = True
            for job in self._jobs.values():
                if job.status in ACTIVE:
                    job.status = FAILED
                    job.interrupted = True
                    job.finished_at = now_iso()
                    job.finished_ts = time.time()
                    job.error = {"code": "interrupted", "exit_code": None, "type": "Interrupted",
                                 "message": "The server stopped before this job finished. Start it again."}
                    self._drop_inputs(job)
                    self._save(job)
            procs = list(self._procs.values())
        for proc in procs:
            try:
                proc.terminate()
            except OSError:
                pass
        self._pool.shutdown(wait=True, cancel_futures=True)


def _run_cli(job: Job, cmd: List[str], env: Dict[str, str], manager: JobManager) -> Tuple[int, str]:
    """Run the CLI; returns (exit code, end of stderr + stdout). ``TIMED_OUT`` = stopped on timeout."""
    ws = manager.workspace(job.token_id)
    ws.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(cmd, cwd=str(ws), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    with manager._lock:
        manager._procs[job.id] = proc
    try:
        try:
            out, err = proc.communicate(timeout=manager.cfg.job_timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            code = TIMED_OUT
    finally:
        with manager._lock:
            manager._procs.pop(job.id, None)
    log = ((err or "").strip() + "\n" + (out or "").strip()).strip()
    return code, log[-LOG_TAIL_CHARS:]
