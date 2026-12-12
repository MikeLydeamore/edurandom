"""Build the Vercel Sandbox snapshot if needed, then try both example scripts in it.

    python manage.py prepare_sandbox            # build if the recipe changed; self-test after a build
    python manage.py prepare_sandbox --selftest # also self-test when nothing was built

vercel-build.sh runs this on production deploys. It never fails the deploy:
if Sandbox isn't reachable the site still goes live, and the first script run
retries the build.
"""

import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from tool import runner, sandbox
from tool.models import SandboxSnapshot

EXAMPLES = Path(settings.BASE_DIR) / "examples"
CASES = [
    ("r", EXAMPLES / "linear-regression" / "generate.R"),
    ("python", EXAMPLES / "linear-regression-python" / "generate.py"),
]
EXPECTED = ["README.md", "data.csv", "key/answers.csv"]


class Command(BaseCommand):
    help = "Build the sandbox snapshot if the recipe changed, and check that both example scripts run in it."

    def add_arguments(self, parser):
        parser.add_argument("--selftest", action="store_true", help="Run the example scripts even if nothing was built.")
        parser.add_argument("--strict", action="store_true", help="Exit with an error if anything fails.")

    def handle(self, *args, selftest=False, strict=False, **options):
        try:
            existed = SandboxSnapshot.objects.filter(recipe_hash=sandbox.RECIPE_HASH).exists()
            started = time.monotonic()
            snapshot_id = sandbox.ensure_snapshot(stdout=self.stdout)
            if existed:
                self.stdout.write(f"Sandbox snapshot {snapshot_id} is up to date.")
            else:
                self.stdout.write(self.style.SUCCESS(f"Built sandbox snapshot {snapshot_id} in {time.monotonic() - started:.0f}s."))
            if selftest or not existed:
                for language, path in CASES:
                    self._selftest(language, path)
        except Exception as exc:
            message = f"Sandbox not ready: {type(exc).__name__}: {exc}"
            if strict:
                raise
            self.stderr.write(self.style.WARNING(message + " (the deploy continues; the first run will retry)"))

    def _selftest(self, language, path):
        payload = {"seed": 12345, "student": {"key": "selftest"}, "params": {"n": 20}}
        name, text = runner._input_file(language, payload)
        harness = runner._harness(language)
        script_name = "script.R" if language == "r" else "script.py"
        job = sandbox.JOB_DIR
        files = {harness.name: harness.read_bytes(), script_name: path.read_bytes(), name: text.encode()}
        cmd = runner._command(language, f"{job}/{harness.name}", f"{job}/{script_name}", f"{job}/{name}", f"{job}/out")
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as tmp:
            sandbox.run_job(files, cmd, Path(tmp), background_teardown=False)
            got = sorted(p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*") if p.is_file())
        if got != EXPECTED:
            raise RuntimeError(f"{language} example wrote {got}, expected {EXPECTED}")
        self.stdout.write(self.style.SUCCESS(f"{language} example ran in the sandbox in {time.monotonic() - started:.1f}s."))
