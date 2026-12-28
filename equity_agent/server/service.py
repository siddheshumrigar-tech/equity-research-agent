"""The eight tools as plain functions. Each returns a JSON-ready dict with ``ok`` true or false.

On failure: ``{"ok": false, "error": {"code": "...", "message": "..."}}``. Error codes are stable strings a host
agent can branch on (``invalid_ticker``, ``invalid_filing_url``, ``invalid_argument``, ``job_already_running``,
``rate_limited``, ``content_too_large``, ``invalid_json``, ``job_not_found``, ``job_not_finished``, ``not_found``,
``draft_required``, plus the engine codes in ``jobs.EXIT_CODES``). Nothing here needs the ``mcp`` package;
``app.py`` only registers these functions.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union
from urllib.parse import quote

from .. import __version__
from .config import ServerConfig
from .jobs import ACTIVE, BATCH, DONE, Job, JobManager, error_code
from .security import (DEFAULT_TOKEN_ID, RateLimiter, SecurityError, check_size, confine, normalise_ticker,
                       normalise_token_id, sanitize_error_message, token_workspace)

# Output files of one ticker: (key, file-name pattern relative to the output dir, media type)
OUTPUT_FILES: Tuple[Tuple[str, str, str], ...] = (
    ("excel", "{sym}_Financial_Model.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("pdf", "{sym}_Equity_Research_Report.pdf", "application/pdf"),
    ("summary", "{sym}_summary.json", "application/json"),
    ("research_pack", "{sym}_research_pack.json", "application/json"),
    ("narrative", "{sym}_narrative.json", "application/json"),
    ("analyst_inputs", "{sym}_analyst_inputs.json", "application/json"),
    ("analyst_inputs_draft", "{sym}_analyst_inputs.draft.json", "application/json"),
    ("history", "history/{sym}.jsonl", "application/x-ndjson"),
    ("pptx", "{sym}_Pitch_Deck.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
)

# Output files of a coverage-mode batch run: (key, file-name relative to the output dir, media type)
BATCH_FILES: Tuple[Tuple[str, str, str], ...] = (
    ("coverage_json", "coverage.json", "application/json"),
    ("coverage_excel", "coverage.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("coverage_pdf", "coverage.pdf", "application/pdf"),
    ("sector_report_json", "sector_report.json", "application/json"),
    ("sector_report_pdf", "sector_report.pdf", "application/pdf"),
)


# Optional outputs listed only when the latest run recorded them (a stale copy from an earlier run is not served):
# output key -> the summary's ``files`` key; batch key -> the ``coverage.json`` ``files`` key
RECORDED_OUTPUTS = {"pptx": "pptx"}
RECORDED_BATCH = {"sector_report_json": "sector_report_json", "sector_report_pdf": "sector_report_pdf"}


def _recorded(output_dir, record_rel: str, files_key: str, rel: str) -> bool:
    """True when the JSON record ``record_rel`` (the summary or coverage.json) lists ``rel`` under ``files``."""
    try:
        data = json.loads(confine(output_dir, record_rel).read_text(encoding="utf-8"))
        name = (data.get("files") or {}).get(files_key)
    except (OSError, ValueError, AttributeError, SecurityError):
        return False
    return isinstance(name, str) and bool(name) and Path(name).name == Path(rel).name


def _current(output_dir, sym: str, key: str, rel: str) -> bool:
    return key not in RECORDED_OUTPUTS or _recorded(output_dir, f"{sym}_summary.json", RECORDED_OUTPUTS[key], rel)


def _current_batch(output_dir, key: str, rel: str) -> bool:
    return key not in RECORDED_BATCH or _recorded(output_dir, "coverage.json", RECORDED_BATCH[key], rel)


def fail(code: str, message: str, **extra) -> dict:
    return {"ok": False, "error": {"code": code, "message": message, **extra}}


def output_files(output_dir, sym: str) -> List[dict]:
    """The ticker's output files that exist: key, name, size, SHA-256, modified time, media type, download path."""
    found = []
    for key, pattern, media in OUTPUT_FILES:
        rel = pattern.format(sym=sym)
        path = confine(output_dir, rel)
        if not path.is_file() or not _current(output_dir, sym, key, rel):
            continue
        stat = path.stat()
        found.append({
            "key": key,
            "name": rel,
            "bytes": stat.st_size,
            "sha256": _sha256(path),
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "media_type": media,
            "download_path": "/files/" + quote(sym, safe="") + "/" + quote(key, safe=""),
        })
    return found


def output_file(output_dir, sym: str, key_or_name: str) -> Optional[Tuple[Path, str, str]]:
    """``(path, name, media type)`` of one allowed output file by key ('pdf') or name, when it exists."""
    for key, pattern, media in OUTPUT_FILES:
        rel = pattern.format(sym=sym)
        if key_or_name in (key, rel, Path(rel).name):
            path = confine(output_dir, rel)
            return (path, rel, media) if path.is_file() and _current(output_dir, sym, key, rel) else None
    return None


def batch_files(output_dir) -> List[dict]:
    """Existing batch coverage files in ``output_dir`` with metadata and ``/files/_batch/<key>`` download path."""
    found = []
    for key, rel, media in BATCH_FILES:
        path = confine(output_dir, rel)
        if not path.is_file() or not _current_batch(output_dir, key, rel):
            continue
        stat = path.stat()
        found.append({
            "key": key,
            "name": rel,
            "bytes": stat.st_size,
            "sha256": _sha256(path),
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "media_type": media,
            "download_path": "/files/_batch/" + quote(key, safe=""),
        })
    return found


def batch_file(output_dir, key: str, allow_filename: bool = False) -> Optional[Tuple[Path, str, str]]:
    """``(path, name, media type)`` of one allowed batch file by key (``coverage_json``, ``coverage_excel``,
    ``coverage_pdf``, ``sector_report_json``, ``sector_report_pdf``), confined inside ``output_dir``."""
    for k, rel, media in BATCH_FILES:
        if key == k or (allow_filename and key == rel):
            path = confine(output_dir, rel)
            return (path, rel, media) if path.is_file() and _current_batch(output_dir, k, rel) else None
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


class ToolService:
    def __init__(self, cfg: ServerConfig, jobs: Optional[JobManager] = None,
                 validate_limiter: Optional[RateLimiter] = None):
        self.cfg = cfg
        self.jobs = jobs or JobManager(cfg)
        self.out = Path(cfg.output_dir).resolve()
        self.validate_limiter = validate_limiter or RateLimiter(cfg.max_validates_per_hour, 3600.0, label="validation")
        self._validate_lock = threading.Lock()  # one in-process model run at a time

    def workspace(self, token_id: str = DEFAULT_TOKEN_ID) -> Path:
        return token_workspace(self.out, token_id)

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _content(self, name: str, content, required: bool) -> Tuple[Optional[str], Any]:
        """``(json text, parsed object)`` for narrative / analyst-inputs CONTENT (a JSON string, or an object from
        clients that send structured arguments). Paths are never accepted: a string must itself be JSON."""
        if content is None or (isinstance(content, str) and not content.strip()):
            if required:
                raise SecurityError("missing_content", f"{name} is required: pass the JSON content.")
            return None, None
        if isinstance(content, (dict, list)):
            text = json.dumps(content, ensure_ascii=False, indent=2)
            check_size(name, text, self.cfg.max_input_bytes)
            data = content
        elif isinstance(content, str):
            check_size(name, content, self.cfg.max_input_bytes)
            try:
                data = json.loads(content)
            except ValueError as exc:
                raise SecurityError("invalid_json", f"{name} is not valid JSON: {exc}. Pass the file's JSON content, "
                                                    f"not a file path.") from exc
            text = content
        else:
            raise SecurityError("invalid_json", f"{name} must be JSON content (a JSON object).")
        if not isinstance(data, dict):
            raise SecurityError("invalid_json", f"{name} must be a JSON object.")
        return text, data

    def _resolve(self, ticker=None, job_id=None, token_id: str = DEFAULT_TOKEN_ID) -> Tuple[str, Optional[Job]]:
        """Ticker (and job, when given) from ``ticker`` or ``job_id``, scoped to ``token_id``."""
        tid = normalise_token_id(token_id)
        job = None
        if job_id:
            job = self.jobs.get(str(job_id), token_id=tid)
            if job is None:
                raise SecurityError("job_not_found", f"No job with id '{str(job_id)[:64]}'.")
            if job.kind == BATCH:
                raise SecurityError(
                    "job_ticker_mismatch",
                    f"Job {job.id} is a batch job; pass ticker='<SYMBOL>' without job_id, or call get_batch_coverage.",
                )
        if ticker:
            sym = normalise_ticker(ticker)
            if job is not None and job.ticker != sym:
                raise SecurityError("job_ticker_mismatch", f"Job {job.id} is for {job.ticker}, not {sym}.")
            return sym, job
        if job is None:
            raise SecurityError("missing_argument", "Pass a ticker or a job_id.")
        return job.ticker, job

    def _job_ready(self, job: Optional[Job]) -> Optional[dict]:
        """An error result when ``job`` cannot serve results yet, else None."""
        if job is None:
            return None
        if job.status in ACTIVE:
            return fail("job_not_finished", f"Job {job.id} is {job.status}. Poll job_status until it is done.",
                        job=job.public())
        return None

    # ------------------------------------------------------------------ #
    # 1. start draft
    # ------------------------------------------------------------------ #
    def start_draft(self, ticker, refresh: bool = False, filing_urls: Optional[Iterable[str]] = None,
                    pptx: bool = False, token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            job, note = self.jobs.start_draft(ticker, refresh=bool(refresh), filing_urls=filing_urls,
                                              pptx=bool(pptx), token_id=token_id)
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        return {"ok": True, "started": not note, "note": note or None, "job": job.public(),
                "next": "Poll job_status(job_id) until status is 'done', then call get_research_pack."}

    # ------------------------------------------------------------------ #
    # 2. start render
    # ------------------------------------------------------------------ #
    def start_render(self, ticker, narrative: Union[Dict[str, Any], str],
                     analyst_inputs: Optional[Union[Dict[str, Any], str]] = None, pptx: bool = False,
                     token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            normalise_ticker(ticker)
            nar_text, _ = self._content("narrative", narrative, required=True)
            ai_text, _ = self._content("analyst_inputs", analyst_inputs, required=False)
            job, note = self.jobs.start_render(ticker, nar_text, ai_text, pptx=bool(pptx), token_id=token_id)
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        return {"ok": True, "started": not note, "note": note or None, "job": job.public(),
                "next": "Poll job_status(job_id). Exit code 6 means the narrative or analyst inputs failed "
                        "validation: fix them (validate_inputs shows every error) and start the render again."}

    # ------------------------------------------------------------------ #
    # 2b. start batch (coverage mode)
    # ------------------------------------------------------------------ #
    def start_batch(self, tickers, refresh: bool = False, refresh_if_new_results: bool = False,
                    fresh_hours: float = 24.0, sector_report: bool = False,
                    token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            job = self.jobs.start_batch(
                tickers,
                refresh=bool(refresh),
                refresh_if_new_results=bool(refresh_if_new_results),
                fresh_hours=fresh_hours,
                sector_report=bool(sector_report),
                token_id=token_id,
            )
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        return {"ok": True, "started": True, "note": None, "job": job.public(),
                "next": "Poll job_status(job_id) until status is 'done', then call get_batch_coverage."}

    # ------------------------------------------------------------------ #
    # 3. job status
    # ------------------------------------------------------------------ #
    def job_status(self, job_id, token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            tid = normalise_token_id(token_id)
            job = self.jobs.get(str(job_id), token_id=tid) if job_id else None
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        if job is None:
            return fail("job_not_found", f"No job with id '{str(job_id)[:64]}'.")
        return {"ok": True, "job": job.public()}

    # ------------------------------------------------------------------ #
    # 4. research pack
    # ------------------------------------------------------------------ #
    def get_research_pack(self, ticker=None, job_id=None, token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            tid = normalise_token_id(token_id)
            sym, job = self._resolve(ticker, job_id, token_id=tid)
            ws = self.workspace(tid)
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        not_ready = self._job_ready(job)
        if not_ready:
            return not_ready
        if job is not None and job.status != DONE:
            return fail(job.error["code"] if job.error else "engine_error",
                        f"Job {job.id} failed: {(job.error or {}).get('message', 'no message')}", job=job.public())
        path = confine(ws, f"{sym}_research_pack.json")
        if not path.is_file():
            return fail("not_found", f"No research pack for {sym}. Run start_draft first.")
        try:
            pack = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return fail("engine_error", f"The research pack for {sym} is not readable.")
        latest = job or self.jobs.latest(sym, status=DONE, token_id=tid)
        return {"ok": True, "ticker": sym, "job": latest.public() if latest else None, "research_pack": pack}

    # ------------------------------------------------------------------ #
    # 5. validate narrative and analyst inputs, without rendering
    # ------------------------------------------------------------------ #
    def validate_inputs(self, ticker, narrative: Optional[Union[Dict[str, Any], str]] = None,
                        analyst_inputs: Optional[Union[Dict[str, Any], str]] = None,
                        token_id: str = DEFAULT_TOKEN_ID) -> dict:
        """The checks a render applies (``analyst_inputs.validate_analyst_inputs``, the model run with the inputs
        applied, ``narrative.check_narrative``), run on cached data only, with every error and lint returned."""
        try:
            tid = normalise_token_id(token_id)
            sym = normalise_ticker(ticker)
            if self.validate_limiter.retry_after(tid) > 0:
                self.validate_limiter.hit(tid)
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        nar_res = {"checked": False, "errors": [], "lint": []}
        ai_res = {"checked": False, "errors": []}
        nar_data = ai_data = ai_text = None
        for name, content, res in (("narrative", narrative, nar_res), ("analyst_inputs", analyst_inputs, ai_res)):
            try:
                text, data = self._content(name, content, required=False)
            except SecurityError as exc:
                if exc.code == "content_too_large":
                    return fail(exc.code, exc.message, **exc.extra)
                res["checked"] = True
                res["errors"].append(exc.message)
                continue
            if data is not None:
                res["checked"] = True
            if name == "narrative":
                nar_data = data
            else:
                ai_data, ai_text = data, text
        if not nar_res["checked"] and not ai_res["checked"]:
            return fail("missing_content", "Pass the narrative JSON content, the analyst inputs JSON content, or both.")

        if not self._validate_lock.acquire(blocking=False):
            return fail("busy", "Validation is currently busy; retry shortly.", retry_after=2)
        try:
            try:
                self.validate_limiter.hit(tid)
            except SecurityError as exc:
                return fail(exc.code, exc.message, **exc.extra)

            from ..analyst_inputs import validate_analyst_inputs
            from ..checks import high_flags
            from ..errors import EquityAgentError, InputValidationError
            from ..narrative import check_narrative
            from ..pipeline import analyse

            if ai_data is not None:
                ai_res["errors"] += validate_analyst_inputs(ai_data, sym)
            use_ai = ai_data is not None and not ai_res["errors"]
            notes: List[str] = []
            tmp = (confine(self.jobs.jobs_dir(tid), f"validate-{uuid.uuid4().hex}.analyst_inputs.json")
                   if use_ai else None)
            res = None
            try:
                if tmp is not None:
                    tmp.write_text(ai_text, encoding="utf-8")
                try:
                    res = self._analyse(analyse, sym, tmp)
                except InputValidationError as exc:  # inputs that do not fit the model (years, segments, SOTP)
                    ai_res["errors"] += _lines(str(exc))
                    use_ai = False
                    if nar_data is not None:
                        res = self._analyse(analyse, sym, None)
            except EquityAgentError as exc:
                code = "draft_required" if exc.exit_code == 5 else error_code(exc.exit_code)
                hint = " Run start_draft for this ticker first." if exc.exit_code == 5 else ""
                msg = sanitize_error_message(
                    str(exc),
                    self.workspace(tid),
                    self.out,
                    self.cfg.cache_dir,
                    Path(__file__).resolve().parents[2],
                    fallback="Engine validation failed.",
                )
                return fail(code, f"{msg}{hint}", exit_code=exc.exit_code)
            except Exception:
                return fail("engine_error", "Unexpected engine error while validating inputs.", exit_code=1)
            finally:
                if tmp is not None:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
            high = [f.code for f in high_flags(res.flags)] if res is not None else []
            if nar_data is not None and res is not None:
                try:
                    errs, lint, _, _ = check_narrative(nar_data, res, high)
                except Exception:
                    return fail("engine_error", "Unexpected engine error while validating narrative.", exit_code=1)
                nar_res["errors"] += errs
                nar_res["lint"] += lint
                if ai_res["errors"]:
                    notes.append("The analyst inputs have errors, so the narrative was checked against the model "
                                 "WITHOUT them. Fix the analyst inputs and validate again.")
        finally:
            self._validate_lock.release()
        if nar_data is not None and not ai_res["checked"]:
            notes.append("No analyst inputs were passed, so the narrative was checked against the model without "
                         "any. A render uses exactly the contents passed to start_render.")
        valid = not nar_res["errors"] and not ai_res["errors"]
        return {"ok": True, "ticker": sym, "valid": valid,
                "would_render": bool(valid and nar_data is not None),
                "narrative": nar_res, "analyst_inputs": ai_res, "high_flags_to_answer": high,
                "notes": notes}

    def _analyse(self, analyse, sym: str, analyst_path):
        # frozen cache + offline: the same data the draft used, and never a network request from this tool
        return analyse(sym, cache_dir=self.cfg.cache_dir, offline=True, frozen_cache=True,
                       analyst_inputs_path=analyst_path)

    # ------------------------------------------------------------------ #
    # 6. summary and files
    # ------------------------------------------------------------------ #
    def get_summary_and_files(self, ticker=None, job_id=None, include_content: Optional[Iterable[str]] = None,
                              token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            tid = normalise_token_id(token_id)
            sym, job = self._resolve(ticker, job_id, token_id=tid)
            ws = self.workspace(tid)
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        not_ready = self._job_ready(job)
        if not_ready:
            return not_ready
        summary = None
        path = confine(ws, f"{sym}_summary.json")
        if path.is_file():
            try:
                summary = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                summary = None
        files = output_files(ws, sym)
        if summary is None and not files:
            return fail("not_found", f"No outputs for {sym}. Run start_draft first.")
        if isinstance(summary, dict) and isinstance(summary.get("files"), dict):
            # server paths mean nothing to a remote caller: report file names only
            summary["files"] = {k: (Path(v).name if isinstance(v, str) else v) for k, v in summary["files"].items()}
        if isinstance(summary, dict) and isinstance(summary.get("analyst_inputs"), str):
            summary["analyst_inputs"] = Path(summary["analyst_inputs"]).name
        latest = self.jobs.latest(sym, token_id=tid)
        result = {"ok": True, "ticker": sym, "job": (job or latest).public() if (job or latest) else None,
                  "summary": summary, "files": files,
                  "download": "GET <server>/files/<TICKER>/<key> with the same Authorization header (recommended for "
                              "binary outputs such as pdf and excel), or pass include_content=[keys] for inline base64 "
                              f"up to {self.cfg.max_file_bytes:,} bytes.",
                  "server_version": __version__}
        if job is not None and latest is not None and latest.id != job.id and latest.created_ts > job.created_ts:
            result["note"] = (f"A later job ({latest.id}, {latest.kind}, {latest.status}) has run for {sym}; the "
                              f"summary and files are the ticker's current outputs.")
        wanted = [include_content] if isinstance(include_content, str) else list(include_content or [])
        if wanted:
            result["contents"] = [self._file_content(ws, sym, str(name)) for name in wanted[:len(OUTPUT_FILES)]]
        return result

    def _file_content(self, ws: Path, sym: str, key: str) -> dict:
        try:
            found = output_file(ws, sym, key)
        except SecurityError as exc:
            return {"key": key[:64], "ok": False, "error": {"code": exc.code, "message": exc.message}}
        if found is None:
            return {"key": key[:64], "ok": False,
                    "error": {"code": "not_found", "message": "Not one of this ticker's output files; use a key or "
                                                              "name from 'files'."}}
        return self._encode_file(key, *found)

    # ------------------------------------------------------------------ #
    # 7. batch coverage and files
    # ------------------------------------------------------------------ #
    def get_batch_coverage(self, include_content: Optional[Iterable[str]] = None,
                           token_id: str = DEFAULT_TOKEN_ID) -> dict:
        try:
            tid = normalise_token_id(token_id)
            ws = self.workspace(tid)
            running = self.jobs.active_batch(token_id=tid)
        except SecurityError as exc:
            return fail(exc.code, exc.message, **exc.extra)
        if running is not None:
            return fail("job_not_finished",
                        f"Batch job {running.id} is {running.status}. Poll job_status until it is done.",
                        job=running.public())
        cov_path = confine(ws, "coverage.json")
        coverage = None
        if cov_path.is_file():
            try:
                coverage = json.loads(cov_path.read_text(encoding="utf-8"))
            except ValueError as exc:
                return fail("engine_error", f"coverage.json is not readable: {exc}")
        files = batch_files(ws)
        if coverage is None and not files:
            return fail("not_found", "No batch coverage outputs found. Run start_batch first.")
        latest = self.jobs.latest_batch(token_id=tid)
        result = {
            "ok": True,
            "job": latest.public() if latest else None,
            "coverage": coverage,
            "files": files,
            "download": "GET <server>/files/_batch/<key> with the same Authorization header, or pass "
                        "include_content=[keys] to receive base64 content here.",
            "server_version": __version__,
        }
        wanted = [include_content] if isinstance(include_content, str) else list(include_content or [])
        if wanted:
            result["contents"] = [self._batch_file_content(ws, str(name)) for name in wanted[:len(OUTPUT_FILES)]]
        return result

    def _batch_file_content(self, ws: Path, key: str) -> dict:
        try:
            found = batch_file(ws, key, allow_filename=True)
        except SecurityError as exc:
            return {"key": key[:64], "ok": False, "error": {"code": exc.code, "message": exc.message}}
        if found is None:
            return {"key": key[:64], "ok": False,
                    "error": {"code": "not_found",
                              "message": "Not one of the batch output files; use coverage_json, coverage_excel, "
                                         "coverage_pdf, sector_report_json or sector_report_pdf."}}
        return self._encode_file(key, *found)

    def _encode_file(self, key: str, path: Path, name: str, media: str) -> dict:
        size = path.stat().st_size
        if size > self.cfg.max_file_bytes:
            return {"key": key, "name": name, "ok": False, "bytes": size,
                    "error": {"code": "file_too_large",
                              "message": f"{name} is {size:,} bytes; the base64 limit is "
                                         f"{self.cfg.max_file_bytes:,}. Use the download route instead."}}
        data = path.read_bytes()
        return {"key": key, "name": name, "ok": True, "bytes": len(data), "media_type": media, "encoding": "base64",
                "sha256": hashlib.sha256(data).hexdigest(), "content_base64": base64.b64encode(data).decode("ascii")}


def _lines(message: str) -> List[str]:
    """Split the engine's 'x failed validation:\\n  - a\\n  - b' message into its items."""
    parts = [p.strip() for p in message.split("\n  - ")]
    return [p for p in (parts[1:] if len(parts) > 1 else parts) if p]
