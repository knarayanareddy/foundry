"""Allowlisted jobs — the only way the UI is allowed to change anything.

A button in the console is not a shell. It is a *name* in this registry,
with a fixed argv, a timeout and a reason. Parameters exist only where they are
validated against a whitelist that is read from disk (profile names, run ids,
case ids) — never interpolated from the request.

Every start and every finish is appended to `evidence/ui/audit.jsonl` with the
exact argv, the actor, the exit code and the duration, so "who ran the eval and
when" is answerable from evidence rather than from memory. The job's own output
lands in `evidence/ui/jobs/<id>/log.txt` and is streamed to the browser while
it runs.

There is deliberately no job for: pushing, merging, editing policy (that is a
reviewed two-step in `policy.py`), deleting evidence, or running arbitrary
commands. Those stay human acts with human evidence.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field

UI_DIR = os.path.join("evidence", "ui")
JOBS_DIR = os.path.join(UI_DIR, "jobs")
AUDIT = os.path.join(UI_DIR, "audit.jsonl")
MAX_LOG_BYTES = 200_000

_LOCK = threading.Lock()
_ACTIVE_LOCK = threading.Lock()


@dataclass(frozen=True)
class JobSpec:
    name: str
    label: str
    why: str
    argv: tuple[str, ...]
    mutating: bool = False
    timeout: int = 900
    param: str = ""          # name of the validated parameter, if any


PY = sys.executable or "python3"

SPECS: tuple[JobSpec, ...] = (
    JobSpec("simulate", "Run simulation",
            "six scripted scenarios through the real state machine — writes new "
            "evidence under evidence/runs/", (PY, "-m", "factory.runner.runner", "simulate"),
            mutating=True),
    JobSpec("evals", "Score eval cases", "the frozen case set + baseline drift",
            (PY, "-m", "factory.evals")),
    JobSpec("review", "Review this branch", "diff vs origin/main, secrets block, rest flags",
            (PY, "-m", "factory.review", "--base", "origin/main", "--fail-on", "high")),
    JobSpec("scan", "Scan the diff", "secret scanner over the branch diff",
            (PY, "-m", "factory.runner.scan", "diff", "--base", "origin/main")),
    JobSpec("monitor", "Run monitors", "synthetic Pulse checks — writes evidence/monitoring/",
            (PY, "-m", "factory.monitor"), mutating=True),
    JobSpec("kpi", "KPI table", "gate pass rate, fix rounds, cost per opened PR",
            (PY, "-m", "factory.kpi")),
    JobSpec("board", "Render the board", "the ten-run page as markdown",
            (PY, "-m", "factory.board", "--runs", "25")),
    JobSpec("doctor", "Environment doctor", "python, git, gh, tokens, harness",
            ("bash", "scripts/doctor.sh")),
    JobSpec("preflight", "Preflight", "would a tick work right now, under this profile",
            (PY, "-m", "factory.runner.runner", "preflight"), param="profile"),
    JobSpec("protect-check", "Check main protection", "governance §5 as a command",
            (PY, "-m", "factory.protection", "--check")),
    JobSpec("connectors", "Check connectors",
            "one short request each: github, model, osv, oidc, opa — the only "
            "outbound request this console makes, and you pressed it",
            (PY, "-m", "factory.web.connectors", "--probe")),
    JobSpec("g4", "G4 board", "PROVEN/OPEN per item, from evidence/live/",
            (PY, "-m", "factory.g4verify")),
)

SPECS_BY_NAME = {spec.name: spec for spec in SPECS}
_ACTIVE: dict[str, dict] = {}


@dataclass
class Job:
    id: str
    name: str
    argv: list[str] = field(default_factory=list)
    status: str = "queued"          # queued | running | ok | failed | timeout
    rc: int | None = None
    started: float = field(default_factory=time.time)
    ended: float | None = None
    log_path: str = ""
    params: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "argv": self.argv,
                "status": self.status, "rc": self.rc,
                "started": self.started, "ended": self.ended,
                "duration": round((self.ended or time.time()) - self.started, 2),
                "log_url": self.log_url(), "params": self.params}

    def log_url(self) -> str:
        """The log as a URL the browser can fetch. The absolute path stays on
        the host: a JSON payload is not the place to publish a filesystem."""
        rel = self.log_path.replace(os.sep, "/")
        marker = "evidence/ui/jobs/"
        cut = rel.find(marker)
        return "/" + rel[cut:] if cut >= 0 else ""


def _audit(root: str, event: dict) -> None:
    path = os.path.join(root, AUDIT)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    event = dict(event, ts=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()))
    with _LOCK:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, sort_keys=True) + "\n")


def read_audit(root: str = ".", limit: int = 200) -> list[dict]:
    path = os.path.join(root, AUDIT)
    out: list[dict] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except OSError:
        return []
    return list(reversed(out))[:limit]


def resolve(name: str, params: dict | None = None,
            allowed: dict[str, set[str]] | None = None) -> tuple[JobSpec, list[str]]:
    """Turn a job name into argv — or refuse. Refusal is the default."""
    spec = SPECS_BY_NAME.get(name)
    if spec is None:
        raise KeyError(f"no such job: {name!r}")
    params = params or {}
    argv = list(spec.argv)
    if spec.param:
        value = str(params.get(spec.param) or "").strip()
        whitelist = (allowed or {}).get(spec.param)
        if whitelist is None:
            raise ValueError(f"job {name!r} needs a {spec.param} whitelist")
        if value not in whitelist:
            raise ValueError(f"{spec.param} {value!r} is not one of the known values")
        argv.append(value)
    if params.get("extra"):
        # any other parameter is a mistake or an attack; both are refused
        raise ValueError("unexpected parameter")
    return spec, argv


def _run(job: Job, spec: JobSpec, cwd: str) -> None:
    os.makedirs(os.path.dirname(job.log_path), exist_ok=True)
    _audit(cwd, {"event": "job.start", "job": job.id, "name": job.name,
            "argv": job.argv, "actor": "ui", "params": job.params})
    job.status = "running"
    with _ACTIVE_LOCK:
        _ACTIVE[job.id] = job.as_dict()
    with open(job.log_path, "w", encoding="utf-8") as log:
        log.write(f"$ {' '.join(job.argv)}\n\n")
        log.flush()
        try:
            proc = subprocess.run(job.argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=spec.timeout)
            job.rc = proc.returncode
            job.status = "ok" if proc.returncode == 0 else "failed"
        except subprocess.TimeoutExpired:
            job.rc = None
            job.status = "timeout"
            log.write(f"\n!! timed out after {spec.timeout}s\n")
        except OSError as exc:
            job.rc = None
            job.status = "failed"
            log.write(f"\n!! could not start: {exc!r}\n")
        job.ended = time.time()
        log.write(f"\n[exit {job.rc} · {job.status} · "
                  f"{round((job.ended or 0) - job.started, 2)}s]\n")
    meta_path = os.path.join(os.path.dirname(job.log_path), "job.json")
    with open(meta_path, "w", encoding="utf-8") as fh:
        # job.json keeps the host path so the finished log can still be read
        # back; the API projection is what hides it (log_url).
        json.dump(dict(job.as_dict(), log_path=job.log_path), fh, indent=2, sort_keys=True)
    _audit(cwd, {"event": "job.finish", "job": job.id, "name": job.name,
            "argv": job.argv, "actor": "ui", "rc": job.rc, "status": job.status,
            "duration": round((job.ended or time.time()) - job.started, 2)})
    with _ACTIVE_LOCK:
        _ACTIVE.pop(job.id, None)
_ACTIVE_LOCK = threading.Lock()


def start(name: str, root: str = ".", params: dict | None = None,
          allowed: dict[str, set[str]] | None = None,
          wait: bool = False) -> Job:
    spec, argv = resolve(name, params, allowed)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    job_id = f"{stamp}-{name}-{uuid.uuid4().hex[:4]}"
    log_path = os.path.abspath(os.path.join(root, JOBS_DIR, job_id, "log.txt"))
    job = Job(id=job_id, name=name, argv=argv, log_path=log_path,
              params=dict(params or {}))
    if wait:
        _run(job, spec, root)
        return job
    # register before the thread starts: a UI that polls immediately after
    # POST must not get a 404 for a job that is about to exist
    with _ACTIVE_LOCK:
        _ACTIVE[job.id] = job.as_dict()
    thread = threading.Thread(target=_run, args=(job, spec, root), daemon=True)
    thread.start()
    return job


def read_log(path: str, limit: int = MAX_LOG_BYTES) -> str:
    try:
        size = os.path.getsize(path)
        with open(path, encoding="utf-8", errors="replace") as fh:
            if size > limit:
                fh.seek(size - limit)
                return "[…truncated…]\n" + fh.read()
            return fh.read()
    except OSError:
        return ""


def get(root: str, job_id: str) -> dict | None:
    """Job state: memory while it runs, `job.json` once it has finished."""
    with _ACTIVE_LOCK:
        if job_id in _ACTIVE:
            meta = dict(_ACTIVE[job_id])
            meta["log_text"] = read_log(meta["log_path"]) if meta.get("log_path") else ""
            return meta
    path = os.path.join(root, JOBS_DIR, job_id, "job.json")
    try:
        with open(path, encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    meta["log_text"] = read_log(meta.get("log_path") or "")
    return meta


def recent(root: str = ".", limit: int = 40) -> list[dict]:
    base = os.path.join(root, JOBS_DIR)
    out: list[dict] = []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base), reverse=True)[:limit]:
        path = os.path.join(base, name, "job.json")
        try:
            with open(path, encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, json.JSONDecodeError):
            meta = {"id": name, "name": "?", "status": "unknown", "rc": None,
                    "started": 0, "ended": None}
        meta.setdefault("duration", round((meta.get("ended") or 0) - (meta.get("started") or 0), 2))
        out.append(meta)
    with _ACTIVE_LOCK:
        for meta in _ACTIVE.values():
            out.insert(0, dict(meta))
    return out
