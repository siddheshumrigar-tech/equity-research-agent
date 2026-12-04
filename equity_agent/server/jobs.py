"""Background jobs: each one runs the CLI in a subprocess, so exit codes and outputs are exactly the CLI's.

Rules (docs: README "Tool server"):

* One job per ticker at a time. A start for a ticker that already has a queued or running job returns that job.
* A draft start returns the last finished draft when it is younger than ``draft_ttl`` and its research pack is
  still on disk, unless ``refresh`` is asked for.
* Every state change is written to ``<output>/.jobs/<job id>.json`` (atomic replace). At start-up the files are
  read back; a job found queued or running was cut off by the restart and is marked failed / interrupted.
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
from typing import Callable, Dict, List, Optional, Tuple

from .config import ServerConfig
from .security import RateLimiter, SecurityError, confine, normalise_ticker

QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
ACTIVE = (QUEUED, RUNNING)
DRAFT, RENDER = "draft", "render"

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
    report_stage: Optional[str] = None  # from summary.json when the job finished: draft | final
    log_tail: str = ""  # end of the CLI's stderr / stdout
    token_id: Optional[str] = None  # which token started the job (a hash label, never the token)

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        names = cls.__dataclass_fields__  # ignore keys written by a newer version
        return cls(**{k: v for k, v in data.items() if k in names})

    def public(self) -> dict:
        """What a tool returns about the job."""
        out = {"job_id": self.id, "kind": self.kind, "ticker": self.ticker, "status": self.status,
               "created_at": self.created_at, "started_at": self.started_at, "finished_at": self.finished_at,
               "exit_code": self.exit_code, "error": self.error, "interrupted": self.interrupted,
               "report_stage": self.report_stage}
        if self.kind == DRAFT:
            out["refresh"] = self.refresh
        else:
            out["has_analyst_inputs"] = self.has_analyst_inputs
        return out


# A runner executes one job and returns (exit code, combined log tail). The default runs the CLI.
Runner = Callable[[Job, List[str], Dict[str, str], "JobManager"], Tuple[int, str]]


class JobManager:
    def __init__(self, cfg: ServerConfig, runner: Optional[Runner] = None,
                 limiter: Optional[RateLimiter] = None):
        self.cfg = cfg
        self.out = Path(cfg.output_dir).resolve()
        self.cache = Path(cfg.cache_dir).resolve()
        self.dir = confine(self.out, ".jobs")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.limiter = limiter or RateLimiter(cfg.rate_limit, cfg.rate_window)
        self._runner = runner or _run_cli
        self._lock = threading.RLock()
        self._jobs: Dict[str, Job] = {}
        self._procs: Dict[str, subprocess.Popen] = {}
        self._closed = False
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(cfg.max_parallel)), thread_name_prefix="equity-job")
        self._load()

    # ------------------------------------------------------------------ #
    # persistence
    # ------------------------------------------------------------------ #
    def _path(self, job_id: str) -> Path:
        return confine(self.dir, f"{job_id}.json")

    def _input_path(self, job_id: str, which: str) -> Path:
        return confine(self.dir, f"{job_id}.{which}.json")

    def _save(self, job: Job) -> None:
        path = self._path(job.id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(job), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _load(self) -> None:
        jobs = []
        for path in sorted(self.dir.glob("*.json")):
            if path.name.count(".") != 1:  # <id>.narrative.json / <id>.analyst_inputs.json are job inputs
                continue
            try:
                job = Job.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError):
                continue  # an unreadable state file must not stop the server
            jobs.append(job)
        jobs.sort(key=lambda j: j.created_ts)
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
            self._path(job.id).unlink()
        except OSError:
            pass

    def _drop_inputs(self, job: Job) -> None:
        for which in ("narrative", "analyst_inputs"):
            try:
                self._input_path(job.id, which).unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------ #
    # queries
    # ------------------------------------------------------------------ #
    def get(self, job_id) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(str(job_id))

    def jobs(self) -> List[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_ts)

    def active(self, ticker: str) -> Optional[Job]:
        with self._lock:
            for job in self._jobs.values():
                if job.ticker == ticker and job.status in ACTIVE:
                    return job
        return None

    def latest(self, ticker: str, kind: Optional[str] = None, status: Optional[str] = None) -> Optional[Job]:
        with self._lock:
            found = [j for j in self._jobs.values() if j.ticker == ticker and (kind is None or j.kind == kind)
                     and (status is None or j.status == status)]
        return max(found, key=lambda j: j.created_ts) if found else None

    def pack_path(self, ticker: str) -> Path:
        return confine(self.out, f"{ticker}_research_pack.json")

    def fresh_draft(self, ticker: str) -> Optional[Job]:
        """The last finished draft when it is young enough and its research pack is still on disk."""
        job = self.latest(ticker, kind=DRAFT, status=DONE)
        if job is None or job.finished_ts is None:
            return None
        if time.time() - job.finished_ts > self.cfg.draft_ttl or not self.pack_path(ticker).is_file():
            return None
        return job

    # ------------------------------------------------------------------ #
    # starting jobs
    # ------------------------------------------------------------------ #
    def start_draft(self, ticker: str, refresh: bool = False, token_id: str = "") -> Tuple[Job, str]:
        """``(job, note)``; ``note`` is '' for a new job, else why an existing job is returned."""
        sym = normalise_ticker(ticker)
        with self._lock:
            self._check_open()
            running = self.active(sym)
            if running is not None:
                return running, f"A {running.kind} job for {sym} is already {running.status}; no new job was started."
            if not refresh:
                fresh = self.fresh_draft(sym)
                if fresh is not None:
                    return fresh, (f"A finished draft for {sym} from {fresh.finished_at} is still fresh; pass "
                                   f"refresh=true to download new data.")
            self.limiter.hit(token_id or "anonymous")
            job = Job(id=uuid.uuid4().hex, kind=DRAFT, ticker=sym, refresh=bool(refresh), token_id=token_id or None)
            self._enqueue(job)
            return job, ""

    def start_render(self, ticker: str, narrative_text: str, analyst_inputs_text: Optional[str] = None,
                     token_id: str = "") -> Tuple[Job, str]:
        """Queue a render with the given file CONTENTS (already size-checked JSON text)."""
        sym = normalise_ticker(ticker)
        with self._lock:
            self._check_open()
            running = self.active(sym)
            if running is not None:
                return running, (f"A {running.kind} job for {sym} is already {running.status}; this render was NOT "
                                 f"started. Wait for that job, then call start_render again.")
            self.limiter.hit(token_id or "anonymous")
            job = Job(id=uuid.uuid4().hex, kind=RENDER, ticker=sym, token_id=token_id or None,
                      has_analyst_inputs=analyst_inputs_text is not None)
            self._input_path(job.id, "narrative").write_text(narrative_text, encoding="utf-8")
            if analyst_inputs_text is not None:
                self._input_path(job.id, "analyst_inputs").write_text(analyst_inputs_text, encoding="utf-8")
            self._enqueue(job)
            return job, ""

    def _check_open(self) -> None:
        if self._closed:
            raise SecurityError("server_stopping", "The server is shutting down; no new jobs are accepted.")

    def _enqueue(self, job: Job) -> None:
        self._jobs[job.id] = job
        self._save(job)
        self._pool.submit(self._work, job.id)

    # ------------------------------------------------------------------ #
    # running jobs
    # ------------------------------------------------------------------ #
    def command(self, job: Job) -> List[str]:
        cmd = list(self.cfg.engine_cmd) + [f"--ticker={job.ticker}", "--output-dir", str(self.out),
                                           "--cache-dir", str(self.cache)]
        if self.cfg.offline:
            cmd.append("--offline")
        if job.kind == RENDER:
            cmd.append("--render")
        elif job.refresh:
            cmd.append("--refresh")
        return cmd

    def environment(self) -> Dict[str, str]:
        env = dict(os.environ)
        pkg_parent = str(Path(__file__).resolve().parents[2])  # so `python -m equity_agent.cli` works from any cwd
        env["PYTHONPATH"] = os.pathsep.join([pkg_parent] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p])
        env.setdefault("MPLBACKEND", "Agg")
        env["EQUITY_AGENT_RUN_LOG_DIR"] = str(confine(self.out, "history"))  # keep every write inside the output dir
        env.pop("EQUITY_AGENT_SERVER_TOKEN", None)  # the engine has no use for the server's secret
        return env

    def _place_inputs(self, job: Job) -> None:
        """Copy the render's contents to the file names the CLI reads. The render is fully defined by the call:
        without analyst inputs, an analyst-inputs file left by an earlier render is removed."""
        shutil.copyfile(self._input_path(job.id, "narrative"), confine(self.out, f"{job.ticker}_narrative.json"))
        target = confine(self.out, f"{job.ticker}_analyst_inputs.json")
        src = self._input_path(job.id, "analyst_inputs")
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
            if job.kind == RENDER:
                self._place_inputs(job)
            code, log = self._runner(job, self.command(job), self.environment(), self)
            error = None
            if code != 0:
                error = self._error_from_outputs(job, code, log)
        except Exception as exc:  # the worker itself failed (not the engine)
            code, log = 1, f"{exc.__class__.__name__}: {exc}"
            error = {"code": "engine_error", "exit_code": 1, "type": exc.__class__.__name__, "message": str(exc)}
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

    def _summary(self, ticker: str) -> Optional[dict]:
        try:
            data = json.loads(confine(self.out, f"{ticker}_summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _report_stage(self, job: Job) -> Optional[str]:
        return (self._summary(job.ticker) or {}).get("report_stage")

    def _error_from_outputs(self, job: Job, code: int, log: str) -> dict:
        """The CLI writes summary.json with status 'error' on failure; use its message, else the end of the log."""
        if code == TIMED_OUT:
            return {"code": "timeout", "exit_code": None, "type": "Timeout",
                    "message": f"The job ran longer than {self.cfg.job_timeout:.0f} s and was stopped."}
        s = self._summary(job.ticker) or {}
        if s.get("status") == "error" and s.get("exit_code") == code and s.get("message"):
            kind, message = s.get("error_type") or "Error", str(s["message"])
        else:
            kind, message = "Error", (log or "").strip()[-1500:] or f"The engine exited with code {code}."
        return {"code": error_code(code), "exit_code": code, "type": kind, "message": message}

    # ------------------------------------------------------------------ #
    def wait(self, job_id: str, timeout: float = 600.0, poll: float = 0.05) -> Job:
        """Block until the job is done or failed (tests and scripts; tools never block)."""
        end = time.time() + timeout
        while time.time() < end:
            job = self.get(job_id)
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
    proc = subprocess.Popen(cmd, cwd=str(manager.out), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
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
