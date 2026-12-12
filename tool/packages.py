"""Working out and installing the packages an educator's script needs."""

import re
import sys

from django.conf import settings
from django.utils import timezone

R_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9.]*[A-Za-z0-9]$|^[A-Za-z]$")
PY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Ship with R itself; never need installing.
R_BUILTIN = {
    "base", "compiler", "datasets", "graphics", "grDevices", "grid", "methods",
    "parallel", "splines", "stats", "stats4", "tcltk", "tools", "utils",
}
# Import name -> pip name, where they differ.
PY_IMPORT_TO_PIP = {
    "sklearn": "scikit-learn",
    "PIL": "pillow",
    "yaml": "pyyaml",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python-headless",
    "dateutil": "python-dateutil",
    "skimage": "scikit-image",
}

R_PATTERNS = [
    re.compile(r"\b(?:library|require|requireNamespace)\s*\(\s*[\"']?([A-Za-z][A-Za-z0-9.]*)"),
    re.compile(r"\b([A-Za-z][A-Za-z0-9.]*):::?[A-Za-z._]"),
]
PY_PATTERNS = [
    re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)", re.M),
    re.compile(r"^\s*from\s+([A-Za-z_][A-Za-z0-9_]*)[\w.]*\s+import\b", re.M),
]


def detect(language, source_text):
    """Packages a script loads, from library()/require()/pkg:: or import lines."""
    found = []
    if language == "r":
        text = re.sub(r"#.*", "", source_text)
        for pattern in R_PATTERNS:
            found += pattern.findall(text)
        names = [n for n in found if n not in R_BUILTIN]
    else:
        for pattern in PY_PATTERNS:
            found += pattern.findall(source_text)
        stdlib = set(sys.stdlib_module_names)
        names = [PY_IMPORT_TO_PIP.get(n, n) for n in found if n not in stdlib and not n.startswith("_")]
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def invalid_names(language, names):
    pattern = R_NAME if language == "r" else PY_NAME
    return [n for n in names if not pattern.match(n)]


def installs_today(user):
    from .models import SandboxRun

    since = timezone.now() - timezone.timedelta(days=1)
    return SandboxRun.objects.filter(owner=user, generation=None, created_at__gte=since).count()


def ensure_script_packages(script):
    """Install whatever the script needs that the sandbox lacks. Updates the
    script's packages_missing/packages_log. Returns a message for the teacher,
    or None if there was nothing to do."""
    from . import sandbox
    from .models import SandboxRun

    names = script.package_list
    if settings.EDURANDOM_RUNNER != "vercel" or not names:
        script.packages_missing, script.packages_log = "", ""
        script.save(update_fields=["packages_missing", "packages_log"])
        return None
    try:
        missing = sandbox.missing_packages(script.language, names, sandbox.ensure_snapshot())
    except Exception:
        missing = names
    if not missing:
        script.packages_missing, script.packages_log = "", ""
        script.save(update_fields=["packages_missing", "packages_log"])
        return None
    if installs_today(script.owner) >= settings.EDURANDOM_PACKAGE_INSTALLS_PER_TEACHER_PER_DAY:
        script.packages_missing = " ".join(missing)
        script.packages_log = "Daily limit on package installs reached. Try again tomorrow."
        script.save(update_fields=["packages_missing", "packages_log"])
        return script.packages_log
    run = SandboxRun.objects.create(owner=script.owner)  # generation=None marks a package install
    try:
        still_missing, log = sandbox.add_packages(script.language, missing)
        run.ok = not still_missing
    except Exception as exc:
        still_missing, log = missing, f"{type(exc).__name__}: {exc}"
    finally:
        run.save(update_fields=["ok"])
    script.packages_missing = " ".join(still_missing)
    script.packages_log = log[-8000:]
    script.save(update_fields=["packages_missing", "packages_log"])
    if still_missing:
        return f"Couldn't install: {', '.join(still_missing)}. Check the spelling, or see the install log on the script page."
    return f"Installed {', '.join(missing)}."
