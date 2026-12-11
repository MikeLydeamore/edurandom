"""Running an educator's script for one student.

Only a "local" runner exists so far: it calls Rscript on the same machine as
the web app. It enforces a time limit and output limits but is NOT a sandbox,
so use it for local development with your own scripts only. The production
runner will start one locked-down container per job (no network, read-only
filesystem, CPU and memory caps) on Fly.io Machines, behind the same
run_generation() interface.
"""

import logging
import subprocess
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.db import transaction

from .models import Generation, GeneratedFile
from .rliteral import to_r

logger = logging.getLogger(__name__)

R_HARNESS = Path(__file__).resolve().parent.parent / "runner" / "r" / "run_generate.R"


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


def _run_r_locally(script_path: Path, payload: dict, outdir: Path, workdir: Path) -> str:
    input_path = workdir / "input.R"
    input_path.write_text(f"edurandom_input <- {to_r(payload)}\n", encoding="utf-8")
    cmd = [settings.EDURANDOM_RSCRIPT, "--vanilla", str(R_HARNESS), str(script_path), str(input_path), str(outdir)]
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
        raise RunError(f"Could not find Rscript ({settings.EDURANDOM_RSCRIPT}). Is R installed?") from exc
    log = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0:
        raise RunError(log or f"Rscript exited with code {proc.returncode}.")
    return log


def run_generation(generation: Generation) -> Generation:
    """Run the activity's script for this student and store the files."""
    activity = generation.activity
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
        script_path = workdir / (Path(script.source.name).name or "generate.R")
        with script.source.open("rb") as src:
            script_path.write_bytes(src.read())

        try:
            if script.language != "r":
                raise RunError(f"Language {script.language!r} is not supported yet.")
            try:
                to_r(payload)
            except (TypeError, ValueError) as exc:
                raise RunError(f"Bad activity parameters: {exc}") from exc
            log = _run_r_locally(script_path, payload, outdir, workdir)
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
