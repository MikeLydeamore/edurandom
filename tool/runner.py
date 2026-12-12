"""Running an educator's script for one student.

Two runners, chosen by settings.EDURANDOM_RUNNER:

- "vercel" (the default on Vercel): each run gets its own throwaway Vercel
  Sandbox microVM with no network and no app secrets. See tool/sandbox.py.
- "local": calls Rscript (or Python) on the same machine as the web app. It
  enforces a time limit and output limits but is NOT a sandbox, so use it for
  local development with your own scripts only.
"""

import json
import logging
import subprocess
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.db import transaction
from django.utils import timezone

from . import sandbox
from .filesets import hand_out_variant
from .models import Generation, GeneratedFile, SandboxRun
from .rliteral import to_r

logger = logging.getLogger(__name__)

RUNNER_DIR = Path(__file__).resolve().parent.parent / "runner"
R_HARNESS = RUNNER_DIR / "r" / "run_generate.R"
PYTHON_HARNESS = RUNNER_DIR / "python" / "run_generate.py"


class RunError(Exception):
    pass


def _collect_outputs(outdir: Path):
    files = sorted(p for p in outdir.rglob("*") if p.is_file())
    if len(files) > settings.EDURANDOM_MAX_OUTPUT_FILES:
        raise RunError(f"The script wrote {len(files)} files; the limit is {settings.EDURANDOM_MAX_OUTPUT_FILES}.")
    total = sum(p.stat().st_size for p in files)
    if total > settings.EDURANDOM_MAX_OUTPUT_BYTES:
        raise RunError(f"The script wrote {total} bytes; the limit is {settings.EDURANDOM_MAX_OUTPUT_BYTES}.")
    if not files:
        raise RunError("The script finished but wrote no files to outdir.")
    return files


def _input_file(language: str, payload: dict):
    """The (filename, text) that passes seed, student and params to the harness."""
    if language == "r":
        try:
            return "input.R", f"edurandom_input <- {to_r(payload)}\n"
        except (TypeError, ValueError) as exc:
            raise RunError(f"Bad activity parameters: {exc}") from exc
    if language == "python":
        return "input.json", json.dumps(payload)
    raise RunError(f"Language {language!r} is not supported yet.")


def _command(language, harness, script, input_path, outdir, rscript="Rscript", python="python3"):
    if language == "r":
        return [rscript, "--vanilla", str(harness), str(script), str(input_path), str(outdir)]
    return [python, "-I", str(harness), str(script), str(input_path), str(outdir)]


def _harness(language: str) -> Path:
    return R_HARNESS if language == "r" else PYTHON_HARNESS


def _run_locally(language: str, script_path: Path, payload: dict, outdir: Path, workdir: Path) -> str:
    name, text = _input_file(language, payload)
    input_path = workdir / name
    input_path.write_text(text, encoding="utf-8")
    cmd = _command(
        language, _harness(language), script_path, input_path, outdir,
        rscript=settings.EDURANDOM_RSCRIPT, python=settings.EDURANDOM_PYTHON,
    )
    try:
        proc = subprocess.run(
            cmd,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=settings.EDURANDOM_RUN_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise RunError(f"The script took longer than {settings.EDURANDOM_RUN_TIMEOUT_SECONDS} seconds.") from exc
    except FileNotFoundError as exc:
        raise RunError(f"Could not find {cmd[0]}. Is it installed?") from exc
    log = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0:
        raise RunError(log or f"The script exited with code {proc.returncode}.")
    return log


def _check_daily_cap(owner_id):
    limit = settings.EDURANDOM_RUNS_PER_TEACHER_PER_DAY
    if not limit:
        return
    since = timezone.now() - timezone.timedelta(days=1)
    used = SandboxRun.objects.filter(owner_id=owner_id, created_at__gte=since).count()
    if used >= limit:
        raise RunError(
            f"This teacher's activities have used today's limit of {limit} script runs. "
            "Students who already have their files can still see them; new files can be made tomorrow."
        )


def _run_in_sandbox(generation: Generation, language: str, script_path: Path, payload: dict, outdir: Path) -> str:
    owner_id = generation.activity.owner_id
    _check_daily_cap(owner_id)
    name, text = _input_file(language, payload)
    script_name = "script.R" if language == "r" else "script.py"
    harness = _harness(language)
    files = {
        harness.name: harness.read_bytes(),
        script_name: script_path.read_bytes(),
        name: text.encode("utf-8"),
    }
    job = sandbox.JOB_DIR
    cmd = _command(language, f"{job}/{harness.name}", f"{job}/{script_name}", f"{job}/{name}", f"{job}/out")
    run = SandboxRun.objects.create(owner_id=owner_id, generation=generation)
    started = time.monotonic()
    try:
        log = sandbox.run_job(files, cmd, outdir)
        run.ok = True
        return log
    except (sandbox.ScriptFailed, sandbox.SandboxUnavailable) as exc:
        raise RunError(str(exc)) from exc
    finally:
        run.duration_seconds = time.monotonic() - started
        run.save(update_fields=["ok", "duration_seconds"])


def run_generation(generation: Generation) -> Generation:
    """Run the activity's script for this student and store the files (or,
    for a file-set activity, hand them their variant)."""
    activity = generation.activity
    if activity.file_set_id:
        return hand_out_variant(generation)
    script = activity.script
    Generation.objects.filter(pk=generation.pk).update(status=Generation.RUNNING)

    payload = {
        "seed": generation.seed,
        "student": {"key": generation.student_key},
        "params": activity.params or {},
    }

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="edurandom-") as tmp:
        workdir = Path(tmp)
        outdir = workdir / "out"
        outdir.mkdir()
        script_path = workdir / Path(script.source.name).name
        with script.source.open("rb") as src:
            script_path.write_bytes(src.read())

        try:
            if settings.EDURANDOM_RUNNER == "vercel":
                log = _run_in_sandbox(generation, script.language, script_path, payload, outdir)
            else:
                log = _run_locally(script.language, script_path, payload, outdir, workdir)
            outputs = _collect_outputs(outdir)
        except RunError as exc:
            logger.warning("Generation %s failed: %s", generation.pk, exc)
            generation.status = Generation.FAILED
            generation.log = str(exc)
            generation.duration_seconds = time.monotonic() - started
            generation.save()
            return generation

        with transaction.atomic():
            generation.files.all().delete()
            for path in outputs:
                rel = path.relative_to(outdir).as_posix()
                with path.open("rb") as fh:
                    gf = GeneratedFile(
                        generation=generation,
                        path=rel,
                        size=path.stat().st_size,
                        is_key=rel.startswith("key/"),
                    )
                    gf.file.save(rel, File(fh), save=False)
                    gf.save()
            generation.status = Generation.READY
            generation.log = log
            generation.duration_seconds = time.monotonic() - started
            generation.save()
    return generation
