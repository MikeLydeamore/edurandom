"""Running educator scripts in Vercel Sandbox.

Every run gets its own throwaway Firecracker microVM, started from a prepared
snapshot that already has R and Python installed:

- no network at all (deny-all egress policy), so scripts can't call out or
  download anything;
- no app secrets: nothing from the web app's environment is passed in, only the
  harness, the script and the student's seed/params;
- 1 vCPU and 2 GB of memory, a hard time limit on the script, and a limit on
  how long the VM itself may live;
- the VM is destroyed straight after the files are copied out.

Cost: on Vercel's Hobby plan Sandbox can't be billed. Hobby includes 5,000
sandbox creations, 5 CPU-hours and 420 GB-hours of memory a month; past that,
new sandboxes are refused until the month resets. Each run here uses one
creation, a few CPU-seconds and ~0.03 GB-hours (2 GB for the 1-minute minimum),
so the creation count is the limit: about 5,000 student datasets a month.

Authentication uses the project's Vercel OIDC token, which Vercel provides to
builds and to each request, so there is no API key to store. For local testing
against real sandboxes, set VERCEL_TOKEN, VERCEL_PROJECT_ID and VERCEL_TEAM_ID.
"""

import contextvars
import hashlib
import re
import io
import json
import logging
import tarfile
import threading
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

# What goes into the base snapshot. Changing anything here rebuilds it from
# scratch on the next production deploy (or on the first run after it).
BASE_IMAGE = "vcr.vercel.com/vercel/sandbox/python:3.14"
APT_PACKAGES = ["r-base-core", "r-recommended", "make"]
BASE_R_PACKAGES = ["dplyr", "tidyr", "readr", "ggplot2"]
BASE_PY_PACKAGES = ["numpy", "pandas", "scipy"]
RECIPE = {"image": BASE_IMAGE, "apt": APT_PACKAGES, "r": BASE_R_PACKAGES, "pip": BASE_PY_PACKAGES, "v": 2}
RECIPE_HASH = hashlib.sha256(json.dumps(RECIPE, sort_keys=True).encode()).hexdigest()

# Precompiled R packages for this Ubuntu release (26.04, "resolute") from Posit
# Package Manager, so installs take seconds instead of compiling for minutes.
R_REPO = "https://packagemanager.posit.co/cran/__linux__/resolute/latest"
R_OPTIONS = (
    f'options(repos = c(CRAN = "{R_REPO}"), HTTPUserAgent = sprintf("R/%s R (%s)", getRversion(), '
    'paste(getRversion(), R.version["platform"], R.version["arch"], R.version["os"])))'
)
# Teacher-requested packages are installed with the network limited to these.
PACKAGE_HOSTS = ["packagemanager.posit.co", "cloud.r-project.org", "pypi.org", "files.pythonhosted.org"]

LIST_INSTALLED = r"""
Rscript -e 'cat(rownames(installed.packages()), sep="
")' | sed 's/^/r:/'
python3 -m pip list --format=freeze 2>/dev/null | cut -d= -f1 | sed 's/^/py:/'
"""


def _install_script(r_packages, py_packages):
    """Bash that installs the given extra packages, carrying on past any that fail."""
    lines = ["set +e"]
    if r_packages:
        vec = ", ".join(f'"{p}"' for p in r_packages)
        lines.append(f"Rscript -e '{R_OPTIONS}; install.packages(c({vec}), Ncpus = 4)' 2>&1 | grep -Ev '^(trying URL|Content type|=+$|downloaded)'")
    for p in py_packages:
        # Wheels only: no package code runs at install time.
        lines.append(f"python3 -m pip install --quiet --no-cache-dir --root-user-action=ignore --only-binary=:all: '{p}' 2>&1 | tail -3")
    lines.append("true")
    return "\n".join(lines) + "\n"


def _base_setup_script(r_extra, py_extra):
    return (
        "set -e\n"
        "export DEBIAN_FRONTEND=noninteractive\n"
        "apt-get update -qq\n"
        f"apt-get install -y -qq --no-install-recommends {' '.join(APT_PACKAGES)} >/dev/null\n"
        "apt-get clean && rm -rf /var/lib/apt/lists/*\n"
        "R --version | head -1\n"
        + _install_script(BASE_R_PACKAGES + list(r_extra), BASE_PY_PACKAGES + list(py_extra))
    )


# The sandbox user's home folder, which already exists, so files can be
# uploaded without a separate mkdir call. Every API call is a ~1 s round trip.
JOB_DIR = "/vercel"
# Runs the script, then packs outdir, in a single command.
WRAPPER = f"""mkdir -p {JOB_DIR}/out || exit 97
"$@"; rc=$?
[ $rc -eq 0 ] || exit $rc
tar -C {JOB_DIR}/out -czf {JOB_DIR}/out.tgz . || exit 98
echo "__EDURANDOM_TGZ_SIZE=$(stat -c %s {JOB_DIR}/out.tgz)" >&2
"""
SIZE_MARKER = re.compile(r"__EDURANDOM_TGZ_SIZE=(\d+)\s*$")
LOG_LIMIT = 20_000


class SandboxUnavailable(Exception):
    """The sandbox service refused or failed; the student can try again later."""


def _sdk():
    from vercel.sandbox import sync

    return sync


def _resources(vcpus=1):
    from vercel.sandbox import SandboxResources

    return SandboxResources(vcpus=vcpus, memory=2048 * vcpus)


def _api_error_message(exc):
    code = getattr(exc, "code", None) or ""
    status = getattr(exc, "status_code", None)
    if status == 429 or "quota" in code or "limit" in code:
        return (
            "The script runner is at its limit right now (too many runs at once, or this month's free "
            "allowance is used up). Please try again later."
        )
    return f"The script runner is unavailable right now ({type(exc).__name__}{': ' + code if code else ''}). Please try again shortly."


def _parse_installed(text):
    r, py = set(), set()
    for line in text.splitlines():
        kind, _, name = line.strip().partition(":")
        if kind == "r" and name:
            r.add(name)
        elif kind == "py" and name:
            py.add(normalise_py(name))
    return sorted(r), sorted(py)


def normalise_py(name):
    return name.lower().replace("_", "-").replace(".", "-")


def _build(source_kwargs, network_policy, setup, stdout=None, kill_after=540, limit=timedelta(minutes=10)):
    """Start a sandbox, run setup as root, list what's installed, snapshot it.
    Returns (snapshot_id, r_installed, py_installed, log)."""
    sdk = _sdk()
    box = sdk.create_sandbox(
        **source_kwargs,
        region=settings.EDURANDOM_SANDBOX_REGION,
        resources=_resources(vcpus=2),
        network_policy=network_policy,
        execution_time_limit=limit,
        persistent=False,
        tags={"app": "edurandom", "kind": "snapshot-builder"},
    )
    try:
        result = box.run_command("bash", ["-c", setup], sudo=True, capture_output=True, kill_after=kill_after)
        log = ((result.stdout or b"") + (result.stderr or b"")).decode("utf-8", "replace")
        if stdout:
            stdout.write(log)
        if result.returncode != 0:
            raise RuntimeError(f"Sandbox setup failed (exit {result.returncode}):\n{log[-4000:]}")
        listed = box.run_command("bash", ["-c", LIST_INSTALLED], capture_output=True, kill_after=60)
        r_installed, py_installed = _parse_installed((listed.stdout or b"").decode("utf-8", "replace"))
        snapshot = box.snapshot(expiration=0)  # keep until we replace it
    finally:
        try:
            box.stop()
        except Exception:  # snapshot() already stops the session
            pass
    return snapshot.id, r_installed, py_installed, log


def _delete_snapshot(snapshot_id):
    try:
        _sdk().get_snapshot(snapshot_id=snapshot_id).delete()
    except Exception as exc:
        logger.warning("Could not delete snapshot %s: %s", snapshot_id, exc)


def ensure_snapshot(stdout=None):
    """Return the current snapshot row for the base recipe, building it from
    scratch if the recipe changed. A rebuild keeps every extra package that
    teachers had added, and deletes the old snapshot."""
    from vercel.sandbox import NetworkPolicy

    from .models import SandboxSnapshot

    current = SandboxSnapshot.objects.filter(recipe_hash=RECIPE_HASH).first()
    if current:
        return current
    previous = SandboxSnapshot.objects.order_by("-created_at").first()
    r_extra = previous.r_extra if previous else []
    py_extra = previous.py_extra if previous else []
    started = time.monotonic()
    snapshot_id, r_installed, py_installed, _ = _build(
        {"image": BASE_IMAGE},
        # Setup of the base needs Ubuntu's mirrors too. Jobs never get a network.
        NetworkPolicy.allow_all(),
        _base_setup_script(r_extra, py_extra),
        stdout=stdout,
    )
    current, _ = SandboxSnapshot.objects.update_or_create(
        recipe_hash=RECIPE_HASH,
        defaults={
            "snapshot_id": snapshot_id,
            "region": settings.EDURANDOM_SANDBOX_REGION,
            "r_installed": r_installed,
            "py_installed": py_installed,
            "r_extra": [p for p in r_extra if p in r_installed],
            "py_extra": [p for p in py_extra if normalise_py(p) in py_installed],
        },
    )
    for old in SandboxSnapshot.objects.exclude(pk=current.pk):
        _delete_snapshot(old.snapshot_id)
        old.delete()
    logger.info("Built sandbox snapshot %s in %.0fs", snapshot_id, time.monotonic() - started)
    return current


def missing_packages(language, packages, snap=None):
    """The packages from this list that the current snapshot doesn't have."""
    from .models import SandboxSnapshot

    snap = snap or SandboxSnapshot.objects.filter(recipe_hash=RECIPE_HASH).first()
    if language == "r":
        have = set(snap.r_installed) if snap else set()
        return [p for p in packages if p not in have]
    have = set(snap.py_installed) if snap else set()
    return [p for p in packages if normalise_py(p) not in have]


def add_packages(language, packages, stdout=None):
    """Install extra packages into the shared snapshot. Returns (missing_after, log).

    Starts from the current snapshot with the network limited to the package
    repositories, installs only what's missing, and swaps the new snapshot in.
    If someone else swapped in a snapshot meanwhile, tries once more on top of
    theirs so neither teacher's packages are lost."""
    from vercel.sandbox import NetworkPolicy, SnapshotSource

    from .models import SandboxSnapshot

    log = ""
    for attempt in range(2):
        snap = ensure_snapshot()
        missing = missing_packages(language, packages, snap)
        if not missing:
            return [], log
        r_new, py_new = (missing, []) if language == "r" else ([], missing)
        snapshot_id, r_installed, py_installed, log = _build(
            {"source": SnapshotSource(snapshot_id=snap.snapshot_id)},
            NetworkPolicy.custom(allow={host: () for host in PACKAGE_HOSTS}),
            _install_script(r_new, py_new),
            stdout=stdout,
            kill_after=settings.EDURANDOM_PACKAGE_BUILD_SECONDS,
            limit=settings.EDURANDOM_PACKAGE_BUILD_SECONDS + 60,
        )
        installed_r = [p for p in r_new if p in r_installed]
        installed_py = [p for p in py_new if normalise_py(p) in py_installed]
        swapped = SandboxSnapshot.objects.filter(pk=snap.pk, snapshot_id=snap.snapshot_id).update(
            snapshot_id=snapshot_id,
            r_installed=r_installed,
            py_installed=py_installed,
            r_extra=sorted(set(snap.r_extra) | set(installed_r)),
            py_extra=sorted(set(snap.py_extra) | set(installed_py)),
        )
        if swapped:
            _delete_snapshot(snap.snapshot_id)
            return missing_packages(language, packages), log
        _delete_snapshot(snapshot_id)  # lost the race; go again on top of the new one
    return missing_packages(language, packages), log


def _safe_extract(data: bytes, outdir: Path):
    """Unpack the job's output tarball, refusing links, odd paths and anything
    over the file-count and size limits before writing a byte."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = tar.getmembers()
        files = [m for m in members if m.isfile()]
        if len(files) > settings.EDURANDOM_MAX_OUTPUT_FILES:
            raise ValueError(f"The script wrote {len(files)} files; the limit is {settings.EDURANDOM_MAX_OUTPUT_FILES}.")
        total = sum(m.size for m in files)
        if total > settings.EDURANDOM_MAX_OUTPUT_BYTES:
            raise ValueError(f"The script wrote {total} bytes; the limit is {settings.EDURANDOM_MAX_OUTPUT_BYTES}.")
        keep = [m for m in members if m.isfile() or m.isdir()]
        tar.extractall(outdir, members=keep, filter="data")


def run_job(files: dict, command: list, outdir: Path, background_teardown: bool = True) -> str:
    """Upload files (name -> bytes) to JOB_DIR, run command there with no
    network, copy JOB_DIR/out back into outdir. Four API calls in all:
    create, upload, run (script + packing), download. Returns the script's log.

    Raises ScriptFailed for problems with the script and SandboxUnavailable for
    problems with the service."""
    from vercel.sandbox import NetworkPolicy, SandboxError, SnapshotSource

    sdk = _sdk()
    timeout = settings.EDURANDOM_RUN_TIMEOUT_SECONDS
    try:
        snapshot_id = ensure_snapshot().snapshot_id
    except SandboxError as exc:
        raise SandboxUnavailable(_api_error_message(exc)) from exc
    except Exception as exc:
        logger.exception("Could not prepare the sandbox snapshot")
        raise SandboxUnavailable("The script runner is still being set up. Please try again in a few minutes.") from exc

    try:
        box = sdk.create_sandbox(
            source=SnapshotSource(snapshot_id=snapshot_id),
            region=settings.EDURANDOM_SANDBOX_REGION,
            resources=_resources(),
            network_policy=NetworkPolicy.deny_all(),
            # The whole VM, including upload and download, must finish in this time.
            execution_time_limit=timeout + 45,
            persistent=False,
            tags={"app": "edurandom", "kind": "job"},
        )
    except SandboxError as exc:
        code = getattr(exc, "code", "") or ""
        if "snapshot" in code or getattr(exc, "status_code", None) == 404:
            # The snapshot was deleted or expired: rebuild it next time.
            _forget_snapshot(snapshot_id)
        logger.warning("Sandbox create failed: %r", exc)
        raise SandboxUnavailable(_api_error_message(exc)) from exc

    try:
        with box.fs.batch(cwd=JOB_DIR) as batch:
            for name, data in files.items():
                batch.write_bytes(name, data)
        result = box.run_command(
            "bash", ["-c", WRAPPER, "bash", *command], cwd=JOB_DIR, kill_after=timeout + 15, capture_output=True
        )
        log = ((result.stdout or b"") + (result.stderr or b"")).decode("utf-8", "replace").strip()
        marker = SIZE_MARKER.search(log)
        log = SIZE_MARKER.sub("", log).strip()
        if len(log) > LOG_LIMIT:
            log = log[:LOG_LIMIT] + "\n[log truncated]"
        if result.returncode == 98 or (result.returncode == 0 and not marker):
            raise ScriptFailed("Could not collect the files the script wrote.")
        if result.returncode != 0:
            if result.returncode in (-9, 137) or result.returncode is None:
                raise ScriptFailed(f"The script took longer than {timeout} seconds or ran out of memory.\n{log}".strip())
            raise ScriptFailed(log or f"The script exited with code {result.returncode}.")
        if int(marker.group(1)) > settings.EDURANDOM_MAX_OUTPUT_BYTES:
            raise ScriptFailed(f"The script wrote more than {settings.EDURANDOM_MAX_OUTPUT_BYTES} bytes.")
        try:
            _safe_extract(box.fs.read_bytes(f"{JOB_DIR}/out.tgz"), outdir)
        except ValueError as exc:
            raise ScriptFailed(str(exc)) from exc
        return log
    except SandboxError as exc:
        logger.warning("Sandbox job failed: %r", exc)
        raise SandboxUnavailable(_api_error_message(exc)) from exc
    finally:
        if background_teardown:
            _destroy_in_background(box)
        else:
            _destroy(box)


def _destroy(box):
    try:
        box.destroy()  # also stops the VM if it's still running
    except Exception as exc:
        logger.warning("Could not destroy sandbox: %r", exc)


def _destroy_in_background(box):
    """Tear the VM down without making the student wait for it (stopping and
    deleting take ~5 s of API calls). If the function is frozen before this
    finishes, the VM's own execution_time_limit stops it a minute or two later;
    even if that happened on every run, memory use would stay inside Hobby's
    allowance (5,000 runs x 2 GB x 105 s = 292 of 420 GB-hours)."""
    ctx = contextvars.copy_context()  # carries this request's OIDC token
    threading.Thread(target=ctx.run, args=(_destroy, box), daemon=True).start()


class ScriptFailed(Exception):
    """The educator's script failed or broke a limit."""
