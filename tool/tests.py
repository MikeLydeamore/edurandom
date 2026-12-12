import csv
import io
import shutil
import tempfile
from datetime import timedelta
from unittest import mock

from django.core import signing
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Activity, Generation
from .runner import run_generation
from .seeds import MAX_SEED, derive_seed, student_key

HAVE_R = shutil.which("Rscript") is not None


class SeedTests(TestCase):
    def test_seed_is_stable_and_in_range(self):
        a = derive_seed("secret", "http://moodle", "42")
        self.assertEqual(a, derive_seed("secret", "http://moodle", "42"))
        self.assertTrue(0 <= a <= MAX_SEED)

    def test_seed_differs_by_student_site_and_activity(self):
        base = derive_seed("secret", "http://moodle", "42")
        self.assertNotEqual(base, derive_seed("secret", "http://moodle", "43"))
        self.assertNotEqual(base, derive_seed("secret", "http://other", "42"))
        self.assertNotEqual(base, derive_seed("other-secret", "http://moodle", "42"))

    def test_student_key_is_activity_independent(self):
        self.assertEqual(student_key("http://moodle", "42"), student_key("http://moodle", "42"))
        self.assertEqual(len(student_key("http://moodle", "42")), 16)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class RunnerTests(TestCase):
    def setUp(self):
        call_command("load_example", stdout=io.StringIO())
        self.activity = Activity.objects.get(script__language="r")

    def make_generation(self, subject):
        return Generation.objects.create(
            activity=self.activity,
            issuer="http://moodle",
            subject=subject,
            seed=derive_seed(self.activity.secret, "http://moodle", subject),
            student_key=student_key("http://moodle", subject),
        )

    def read_csv(self, gen, path):
        f = gen.files.get(path=path)
        return list(csv.DictReader(io.TextIOWrapper(f.file.open("rb"), encoding="utf-8")))

    def test_example_script_runs_and_is_reproducible(self):
        if not HAVE_R:
            self.skipTest("Rscript not installed")
        gen = run_generation(self.make_generation("42"))
        self.assertEqual(gen.status, Generation.READY, gen.log)
        self.assertEqual(sorted(f.path for f in gen.files.all()), ["README.md", "data.csv", "key/answers.csv"])
        self.assertEqual(len(self.read_csv(gen, "data.csv")), 50)
        self.assertTrue(gen.files.get(path="key/answers.csv").is_key)

        # Regenerating the same student gives identical data; another student differs.
        first = self.read_csv(gen, "data.csv")
        again = run_generation(gen)
        self.assertEqual(first, self.read_csv(again, "data.csv"))
        other = run_generation(self.make_generation("43"))
        self.assertNotEqual(first, self.read_csv(other, "data.csv"))

    def test_failing_script_is_reported(self):
        if not HAVE_R:
            self.skipTest("Rscript not installed")
        script = self.activity.script
        script.source.save("broken.R", io.BytesIO(b"generate <- function(seed, student, params, outdir) stop('boom')"))
        gen = run_generation(self.make_generation("44"))
        self.assertEqual(gen.status, Generation.FAILED)
        self.assertIn("boom", gen.log)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class PageTests(TestCase):
    def setUp(self):
        call_command("load_example", stdout=io.StringIO())
        self.activity = Activity.objects.get(script__language="r")
        self.gen = Generation.objects.create(
            activity=self.activity, issuer="i", subject="s", seed=1, student_key="k", status=Generation.READY
        )
        self.gen.files.create(path="data.csv", size=3, file="x.csv")
        self.gen.files.create(path="key/answers.csv", size=3, is_key=True, file="y.csv")

    def page(self, instructor):
        token = signing.dumps({"g": self.gen.pk, "i": instructor}, salt="generation")
        return self.client.get(reverse("generation", args=[token]))

    def test_student_page_hides_answer_key(self):
        resp = self.page(False)
        self.assertContains(resp, "data.csv")
        self.assertNotContains(resp, "answers.csv")

    def test_instructor_page_shows_answer_key(self):
        self.assertContains(self.page(True), "answers.csv")

    def test_pending_page_shows_spinner_and_run_link(self):
        Generation.objects.filter(pk=self.gen.pk).update(status=Generation.PENDING)
        resp = self.page(False)
        self.assertContains(resp, "Preparing your dataset")
        self.assertContains(resp, "/run/")

    def test_run_endpoint_claims_pending_generation_once(self):
        Generation.objects.filter(pk=self.gen.pk).update(status=Generation.PENDING)
        token = signing.dumps({"g": self.gen.pk, "i": False}, salt="generation")
        url = reverse("generation_run", args=[token])

        def finish(gen):
            Generation.objects.filter(pk=gen.pk).update(status=Generation.READY)
            gen.status = Generation.READY
            return gen

        with mock.patch("tool.views.run_generation", side_effect=finish) as run:
            self.assertEqual(self.client.post(url).json(), {"status": "ready"})
            self.assertEqual(self.client.post(url).json(), {"status": "ready"})
        self.assertEqual(run.call_count, 1)

    def test_run_endpoint_leaves_a_fresh_running_generation_alone(self):
        Generation.objects.filter(pk=self.gen.pk).update(status=Generation.RUNNING, updated_at=timezone.now())
        token = signing.dumps({"g": self.gen.pk, "i": False}, salt="generation")
        with mock.patch("tool.views.run_generation") as run:
            resp = self.client.post(reverse("generation_run", args=[token]))
        self.assertEqual(resp.json(), {"status": "running"})
        run.assert_not_called()

    def test_run_endpoint_takes_over_a_stale_run(self):
        old = timezone.now() - timedelta(minutes=10)
        Generation.objects.filter(pk=self.gen.pk).update(status=Generation.RUNNING, updated_at=old)
        token = signing.dumps({"g": self.gen.pk, "i": False}, salt="generation")
        with mock.patch("tool.views.run_generation", side_effect=lambda g: g) as run:
            self.client.post(reverse("generation_run", args=[token]))
        run.assert_called_once()

    def test_readme_is_rendered_as_sanitised_markdown(self):
        from .rendering import render_markdown

        html = render_markdown("# Task\n\nFit **y** on `x`.\n\n<script>alert(1)</script>[x](javascript:alert(1))")
        self.assertIn("<h1>Task</h1>", html)
        self.assertIn("<strong>y</strong>", html)
        self.assertIn("<code>x</code>", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("javascript:", html)

    def test_tampered_token_is_rejected(self):
        self.assertEqual(self.client.get(reverse("generation", args=["nope"])).status_code, 404)

    def test_download_redirects_to_presigned_link_with_object_storage(self):
        f = self.gen.files.get(path="data.csv")
        token = signing.dumps({"f": f.pk}, salt="download")
        with override_settings(USE_S3=True), mock.patch(
            "django.core.files.storage.FileSystemStorage.url", return_value="https://bucket.example/x.csv?sig=1"
        ) as url:
            resp = self.client.get(reverse("download", args=[token]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "https://bucket.example/x.csv?sig=1")
        self.assertEqual(
            url.call_args.kwargs["parameters"], {"ResponseContentDisposition": "attachment; filename*=UTF-8''data.csv"}
        )

    def test_jwks_endpoint(self):
        self.assertEqual(self.client.get(reverse("lti:jwks")).json(), {"keys": []})


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class PythonRunnerTests(TestCase):
    def setUp(self):
        call_command("load_example", stdout=io.StringIO())
        self.activity = Activity.objects.get(script__language="python")

    def test_python_example_runs_and_is_reproducible(self):
        def gen(subject):
            return run_generation(
                Generation.objects.create(
                    activity=self.activity, issuer="i", subject=subject,
                    seed=derive_seed(self.activity.secret, "i", subject), student_key=subject,
                )
            )

        a = gen("1")
        self.assertEqual(a.status, Generation.READY, a.log)
        self.assertEqual(sorted(f.path for f in a.files.all()), ["README.md", "data.csv", "key/answers.csv"])
        data = a.files.get(path="data.csv").file.open("rb").read()
        self.assertEqual(data, run_generation(a).files.get(path="data.csv").file.open("rb").read())
        self.assertNotEqual(data, gen("2").files.get(path="data.csv").file.open("rb").read())


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class EducatorTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_user("ed", "ed@example.com", "pw-123456!")
        self.other = get_user_model().objects.create_user("other", "other@example.com", "pw-123456!")
        self.client.force_login(self.user)

    def upload(self, name, content, language="r"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client.post(
            reverse("script_new"),
            {"name": "My script", "language": language, "source": SimpleUploadedFile(name, content)},
        )

    def test_dashboard_requires_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

    def test_upload_checks_extension_and_generate(self):
        self.assertContains(self.upload("x.py", b"def generate(): pass"), "should be a .r file")
        self.assertContains(self.upload("x.R", b"f <- 1"), "must define a function called generate")
        resp = self.upload("x.R", b"generate <- function(seed, student, params, outdir) {}")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.user.scripts.count(), 1)

    def test_activity_params_must_be_json_object(self):
        from .models import Script

        script = Script.objects.create(name="s", owner=self.user, source="x.R")
        resp = self.client.post(reverse("activity_new"), {"title": "t", "script": script.pk, "params": "[1]"})
        self.assertContains(resp, "must be a JSON object")
        resp = self.client.post(reverse("activity_new"), {"title": "t", "script": script.pk, "params": '{"n": 3}'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Activity.objects.get(title="t").params, {"n": 3})

    def test_cannot_see_someone_elses_activity(self):
        from .models import Script

        script = Script.objects.create(name="s", owner=self.other, source="x.R")
        activity = Activity.objects.create(title="theirs", script=script, owner=self.other)
        self.assertEqual(self.client.get(reverse("activity_detail", args=[activity.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("activity_keys", args=[activity.pk])).status_code, 404)

    def test_preview_and_answer_keys(self):
        if not HAVE_R:
            self.skipTest("Rscript not installed")
        call_command("load_example", stdout=io.StringIO())
        activity = Activity.objects.get(script__language="r")
        activity.owner = self.user
        activity.save()
        resp = self.client.post(reverse("activity_detail", args=[activity.pk]), {"seed": 7})
        self.assertContains(resp, "answer key")
        self.assertContains(resp, "&quot;x&quot;,&quot;y&quot;")  # first lines of data.csv shown

        # Previews don't count as students; real students appear in the keys CSV.
        for subject in ("10", "11"):
            run_generation(
                Generation.objects.create(
                    activity=activity, issuer="http://moodle", subject=subject,
                    seed=derive_seed(activity.secret, "http://moodle", subject), student_key=f"k{subject}",
                )
            )
        rows = list(csv.DictReader(io.StringIO(self.client.get(reverse("activity_keys", args=[activity.pk])).content.decode())))
        self.assertEqual([r["moodle_user_id"] for r in rows], ["10", "11"])
        self.assertIn("true_slope", rows[0])


class HomePageTests(TestCase):
    def test_home_explains_and_shows_registration_url(self):
        resp = self.client.get(reverse("home"))
        self.assertContains(resp, "How it works")
        self.assertContains(resp, "/lti/register/")
        self.assertContains(resp, reverse("account_signup"))


class FakeSandbox:
    """Stands in for a Vercel Sandbox: JOB_DIR maps to a local temp folder and
    commands run locally with that path swapped in."""

    created = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.root = tempfile.mkdtemp(prefix="fake-sandbox-")
        self.stopped = self.destroyed = False
        self.fs = self
        FakeSandbox.created.append(self)

    def _local(self, path):
        from .sandbox import JOB_DIR

        return str(path).replace(JOB_DIR, self.root)

    # fs
    def mkdir(self, path, recursive=True):
        import os

        os.makedirs(self._local(path), exist_ok=True)

    def batch(self, cwd):
        box = self

        class Batch:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def write_bytes(self, name, data, mode=None):
                with open(f"{box._local(cwd)}/{name}", "wb") as fh:
                    fh.write(data)

        return Batch()

    def read_bytes(self, path):
        with open(self._local(path), "rb") as fh:
            return fh.read()

    # commands
    def run_command(self, command, args=(), cwd=None, kill_after=None, capture_output=False, **kw):
        import subprocess
        import sys

        command = sys.executable if command == "python3" else command
        argv = [command] + [self._local(a) for a in args]
        proc = subprocess.run(argv, cwd=self._local(cwd) if cwd else None, capture_output=True, timeout=kill_after)
        return mock.Mock(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)

    def snapshot(self, expiration=None):
        return mock.Mock(id="snap_fake")

    def stop(self):
        self.stopped = True

    def destroy(self):
        self.destroyed = True


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"),
    EDURANDOM_RUNNER="vercel",
    EDURANDOM_RUNS_PER_TEACHER_PER_DAY=3,
)
class SandboxRunnerTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        call_command("load_example", stdout=io.StringIO())
        self.activity = Activity.objects.get(script__language="python")
        self.activity.owner = get_user_model().objects.create_user("t", "t@example.com", "pw")
        self.activity.save()
        FakeSandbox.created = []
        fake_sdk = mock.Mock(create_sandbox=lambda **kw: FakeSandbox(**kw), get_snapshot=mock.Mock())
        self.builds = []

        def fake_build(source_kwargs, network_policy, setup, **kw):
            self.builds.append((source_kwargs, network_policy, setup))
            n = len(self.builds)
            r = ["base", "dplyr"] + (["lme4"] if "lme4" in setup else [])
            return f"snap_{n}", r, ["numpy", "pandas"], "log"

        patches = [
            ("tool.sandbox._sdk", mock.Mock(return_value=fake_sdk)),
            ("tool.sandbox._build", fake_build),
            ("tool.sandbox._destroy_in_background", lambda box: box.destroy()),
        ]
        for target, value in patches:
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def gen(self, subject):
        return run_generation(
            Generation.objects.create(
                activity=self.activity, issuer="i", subject=subject,
                seed=derive_seed(self.activity.secret, "i", subject), student_key=subject,
            )
        )

    def test_runs_in_locked_down_sandbox_and_cleans_up(self):
        from vercel.sandbox import NetworkPolicy

        from .models import SandboxRun, SandboxSnapshot

        g = self.gen("1")
        self.assertEqual(g.status, Generation.READY, g.log)
        self.assertEqual(sorted(f.path for f in g.files.all()), ["README.md", "data.csv", "key/answers.csv"])
        # One snapshot build, then one job sandbox.
        (job,) = FakeSandbox.created
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(SandboxSnapshot.objects.get().snapshot_id, "snap_1")
        self.assertEqual(job.kwargs["network_policy"], NetworkPolicy.deny_all())
        self.assertEqual(job.kwargs["resources"].vcpus, 1)
        self.assertNotIn("env", job.kwargs)
        self.assertTrue(job.destroyed)
        self.assertTrue(SandboxRun.objects.get().ok)
        # Same student, same files; the snapshot is reused.
        again = run_generation(g)
        self.assertEqual(len(FakeSandbox.created), 2)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(
            g.files.get(path="data.csv").file.open("rb").read(), again.files.get(path="data.csv").file.open("rb").read()
        )

    def test_teacher_packages_are_added_to_the_shared_snapshot(self):
        from vercel.sandbox import NetworkPolicy

        from .models import SandboxSnapshot, Script
        from .packages import ensure_script_packages

        script = Script.objects.create(owner=self.activity.owner, name="s", language="r", packages="dplyr lme4 notapkg")
        note = ensure_script_packages(script)
        self.assertEqual(len(self.builds), 2)  # base, then the extras on top of it
        source, policy, setup = self.builds[1]
        self.assertEqual(source["source"].snapshot_id, "snap_1")
        self.assertEqual(policy, NetworkPolicy.custom(allow={h: () for h in ["packagemanager.posit.co", "cloud.r-project.org", "pypi.org", "files.pythonhosted.org"]}))
        self.assertIn('"lme4"', setup)
        self.assertNotIn('"dplyr"', setup)  # already there
        snap = SandboxSnapshot.objects.get()
        self.assertEqual(snap.snapshot_id, "snap_2")
        self.assertEqual(snap.r_extra, ["lme4"])
        self.assertEqual(script.packages_missing, "notapkg")
        self.assertIn("notapkg", note)
        # Nothing new to install: no build.
        script.packages = "lme4"
        ensure_script_packages(script)
        self.assertEqual(len(self.builds), 2)
        self.assertEqual(script.packages_missing, "")

    def test_daily_cap_per_teacher(self):
        for i in range(3):
            self.assertEqual(self.gen(str(i)).status, Generation.READY)
        capped = self.gen("99")
        self.assertEqual(capped.status, Generation.FAILED)
        self.assertIn("today's limit", capped.log)

    def test_script_error_is_reported(self):
        from django.core.files.base import ContentFile

        self.activity.script.source.save("bad.py", ContentFile(b"def generate(seed, student, params, outdir):\n    raise ValueError('boom')\n"))
        g = self.gen("1")
        self.assertEqual(g.status, Generation.FAILED)
        self.assertIn("boom", g.log)

    def test_tarball_limits(self):
        from pathlib import Path

        from .sandbox import _safe_extract

        buf = io.BytesIO()
        import tarfile

        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for i in range(30):
                info = tarfile.TarInfo(f"f{i}.txt")
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "files; the limit"):
            _safe_extract(buf.getvalue(), Path(tempfile.mkdtemp()))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class StarterTests(TestCase):
    def test_starter_adds_script_and_activity(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user("s", "s@example.com", "pw")
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse("dashboard")), "Use the Python starter")
        response = self.client.post(reverse("starter", args=["python"]))
        activity = Activity.objects.get(owner=user)
        self.assertRedirects(response, reverse("activity_detail", args=[activity.pk]))
        self.assertEqual(activity.script.owner, user)
        self.assertEqual(activity.params, {"n": 50})
        page = self.client.get(reverse("script_detail", args=[activity.script.pk]))
        self.assertContains(page, "Save and install")
        self.assertEqual(self.client.post(reverse("starter", args=["julia"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("starter", args=["r"])).status_code, 405)


class PackageDetectionTests(TestCase):
    def test_detects_r_and_python_packages(self):
        from .packages import detect, invalid_names

        r = 'library(dplyr)\nrequire("lme4")\nx <- broom::tidy(m)\nlibrary(stats) # library(fake)\n'
        self.assertEqual(detect("r", r), ["dplyr", "lme4", "broom"])
        py = "import csv\nimport numpy as np\nfrom sklearn.linear_model import LinearRegression\nfrom pathlib import Path\n"
        self.assertEqual(detect("python", py), ["numpy", "scikit-learn"])
        self.assertEqual(invalid_names("r", ["ok.pkg", "bad;rm", "x"]), ["bad;rm"])
        self.assertEqual(invalid_names("python", ["scikit-learn", "a b", "'q'"]), ["a b", "'q'"])


class LaunchNameTests(TestCase):
    def test_name_from_launch_claims(self):
        from .lti import _launch_name

        self.assertEqual(_launch_name({"name": " Ada Lovelace "}), "Ada Lovelace")
        self.assertEqual(_launch_name({"given_name": "Ada", "family_name": "Lovelace"}), "Ada Lovelace")
        self.assertEqual(_launch_name({}), "")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class BundleTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.core.files.base import ContentFile

        from .models import PREVIEW_ISSUER, Script

        self.user = get_user_model().objects.create_user("ed", "ed@example.com", "pw-123456!")
        script = Script.objects.create(name="s", owner=self.user, source="x.R")
        self.activity = Activity.objects.create(title="Week 3 data", script=script, owner=self.user)
        for subject, name in (("10", "Ada Lovelace"), ("11", ""), (PREVIEW_ISSUER, "")):
            gen = Generation.objects.create(
                activity=self.activity, issuer=PREVIEW_ISSUER if subject == PREVIEW_ISSUER else "i",
                subject=subject, seed=int(subject) if subject.isdigit() else 1, student_key=f"k{subject[:5]}",
                student_name=name, status=Generation.READY,
            )
            for path, text in (("data.csv", f"x\n{subject}\n"), ("key/answers.csv", f"slope\n{subject}\n")):
                f = gen.files.model(generation=gen, path=path, size=len(text), is_key=path.startswith("key/"))
                f.file.save(path, ContentFile(text.encode()), save=True)

    def unzip(self, resp):
        import zipfile

        body = b"".join(resp.streaming_content) if resp.streaming else resp.content
        return zipfile.ZipFile(io.BytesIO(body))

    def test_educator_bundle_has_a_folder_per_student_and_an_index(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("activity_bundle", args=[self.activity.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("week-3-data-datasets.zip", resp["Content-Disposition"])
        zf = self.unzip(resp)
        self.assertEqual(
            sorted(zf.namelist()),
            ["ada-lovelace-10/data.csv", "ada-lovelace-10/key/answers.csv", "answer-keys.csv",
             "students.csv", "user-11/data.csv", "user-11/key/answers.csv"],
        )
        self.assertEqual(zf.read("user-11/data.csv"), b"x\n11\n")
        index = list(csv.DictReader(io.StringIO(zf.read("students.csv").decode())))
        self.assertEqual([(r["folder"], r["name"]) for r in index], [("ada-lovelace-10", "Ada Lovelace"), ("user-11", "")])

    def test_bundle_needs_owner_or_class_token(self):
        from django.contrib.auth import get_user_model

        self.client.force_login(get_user_model().objects.create_user("o", "o@example.com", "pw-123456!"))
        self.assertEqual(self.client.get(reverse("activity_bundle", args=[self.activity.pk])).status_code, 404)
        token = signing.dumps({"a": str(self.activity.pk)}, salt="class")
        self.assertEqual(len(self.unzip(self.client.get(reverse("class_bundle", args=[token]))).namelist()), 6)

    def test_bundle_goes_through_object_storage(self):
        self.client.force_login(self.user)
        with override_settings(USE_S3=True), mock.patch(
            "django.core.files.storage.FileSystemStorage.url", return_value="https://bucket.example/b.zip?sig=1"
        ) as url:
            resp = self.client.get(reverse("activity_bundle", args=[self.activity.pk]))
        self.assertEqual(resp["Location"], "https://bucket.example/b.zip?sig=1")
        self.assertTrue(url.call_args.args[0].startswith(f"bundles/{self.activity.pk}/"))


def make_zip(entries):
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="edurandom-test-media-"))
class FileSetTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_user("ed", "ed@example.com", "pw-123456!")
        self.client.force_login(self.user)

    def upload(self, entries, name="Week 4 sets"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        data = entries if isinstance(entries, bytes) else make_zip(entries)
        return self.client.post(
            reverse("file_set_new"), {"name": name, "archive": SimpleUploadedFile("sets.zip", data)}
        )

    def good_zip(self):
        return {
            # Zipping the folder itself adds a wrapper folder; that's fine.
            "sets/variant-10/data.csv": "x\n10\n",
            "sets/variant-2/data.csv": "x\n2\n",
            "sets/variant-2/README.md": "# Variant two",
            "sets/variant-2/key/answers.csv": "slope\n2.5\n",
            "sets/variant-1/data.csv": "x\n1\n",
            "sets/variant-1/key/answers.csv": "slope\n1.5\n",
            "sets/variant-10/key/answers.csv": "slope\n10.5\n",
            "__MACOSX/sets/._data.csv": "junk",
            "sets/.DS_Store": "junk",
        }

    def test_upload_stores_variants_in_natural_order(self):
        from .models import FileSet

        resp = self.upload(self.good_zip())
        fs = FileSet.objects.get()
        self.assertRedirects(resp, reverse("file_set_detail", args=[fs.pk]))
        self.assertEqual([v.name for v in fs.variants.all()], ["variant-1", "variant-2", "variant-10"])
        v2 = fs.variants.get(name="variant-2")
        self.assertEqual([(f.path, f.is_key) for f in v2.files.all()],
                         [("README.md", False), ("data.csv", False), ("key/answers.csv", True)])
        self.assertEqual(v2.files.get(path="data.csv").file.open("rb").read(), b"x\n2\n")
        self.assertContains(self.client.get(reverse("file_set_detail", args=[fs.pk])), "variant-10")

    def test_bad_zips_are_rejected(self):
        from .models import FileSet

        cases = {
            b"not a zip": "zip file we can read",
            make_zip({"variant-1/../../etc/passwd": "x"}): "outside its folders",
            make_zip({"/abs/data.csv": "x", "variant-1/data.csv": "x"}): "outside its folders",
            make_zip({"data.csv": "x", "variant-1/data.csv": "x"}): "Put every file inside a variant folder",
            make_zip({"variant-1/key/answers.csv": "x"}): "only has answer-key files",
            make_zip({f"variant-1/f{i}.csv": "x" for i in range(21)}): "at most 20",
        }
        for data, message in cases.items():
            self.assertContains(self.upload(data), message, msg_prefix=message)
        with override_settings(EDURANDOM_MAX_FILESET_BYTES=10):
            self.assertContains(self.upload({"variant-1/data.csv": "x" * 11}), "more than 0 MB")
        with override_settings(EDURANDOM_MAX_FILESET_ZIP_BYTES=10):
            self.assertContains(self.upload({"variant-1/data.csv": "x"}), "at most 0 MB")
        self.assertFalse(FileSet.objects.exists())

    def test_students_get_variants_round_robin_and_keep_them(self):
        from .models import FileSet, PREVIEW_ISSUER

        self.upload(self.good_zip())
        fs = FileSet.objects.get()
        resp = self.client.post(reverse("activity_new"), {"title": "Week 4", "file_set": fs.pk})
        activity = Activity.objects.get(title="Week 4")
        self.assertRedirects(resp, reverse("activity_detail", args=[activity.pk]))
        self.assertIsNone(activity.script)

        # Previews never take a variant from the rotation.
        Generation.objects.create(activity=activity, issuer=PREVIEW_ISSUER, subject="1", seed=1, student_key="p")

        def open_as(subject):
            gen, _ = Generation.objects.get_or_create(
                activity=activity, issuer="http://moodle", subject=subject,
                defaults={"seed": 1, "student_key": f"k{subject}"},
            )
            return run_generation(gen)

        got = [open_as(s) for s in ("a", "b", "c", "d")]
        self.assertTrue(all(g.status == Generation.READY for g in got))
        self.assertEqual([g.variant.name for g in got], ["variant-1", "variant-2", "variant-10", "variant-1"])
        b = got[1]
        self.assertEqual(sorted(f.path for f in b.student_files()), ["README.md", "data.csv"])
        self.assertEqual(b.readme().file.open("rb").read(), b"# Variant two")
        # Opening again keeps the same variant, and shares the stored file.
        again = open_as("b")
        self.assertEqual(again.variant.name, "variant-2")
        self.assertEqual(again.files.get(path="data.csv").file.name,
                         fs.variants.get(name="variant-2").files.get(path="data.csv").file.name)

        rows = list(csv.DictReader(io.StringIO(self.client.get(reverse("activity_keys", args=[activity.pk])).content.decode())))
        self.assertEqual([(r["moodle_user_id"], r["variant"], r["slope"]) for r in rows],
                         [("a", "variant-1", "1.5"), ("b", "variant-2", "2.5"), ("c", "variant-10", "10.5"), ("d", "variant-1", "1.5")])

        page = self.client.get(reverse("activity_detail", args=[activity.pk]))
        self.assertContains(page, "What students get")
        self.assertNotContains(page, "Run preview")

        import zipfile
        resp = self.client.get(reverse("activity_bundle", args=[activity.pk]))
        zf = zipfile.ZipFile(io.BytesIO(b"".join(resp.streaming_content)))
        self.assertEqual(zf.read("user-b/data.csv"), b"x\n2\n")
        self.assertIn("variant", zf.read("students.csv").decode().splitlines()[0])

    def test_activity_needs_exactly_one_source(self):
        from .models import FileSet, Script

        self.upload(self.good_zip())
        fs = FileSet.objects.get()
        script = Script.objects.create(name="s", owner=self.user, source="x.R")
        for data in ({"title": "t"}, {"title": "t", "file_set": fs.pk, "script": script.pk}):
            self.assertContains(self.client.post(reverse("activity_new"), data), "Choose either a script or a file set")

    def test_files_are_private_to_the_owner(self):
        from django.contrib.auth import get_user_model

        from .models import FileSet, VariantFile

        self.upload(self.good_zip())
        vf = VariantFile.objects.first()
        self.assertEqual(self.client.get(reverse("variant_file", args=[vf.pk])).status_code, 200)
        self.client.force_login(get_user_model().objects.create_user("o", "o@example.com", "pw-123456!"))
        self.assertEqual(self.client.get(reverse("variant_file", args=[vf.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("file_set_detail", args=[FileSet.objects.get().pk])).status_code, 404)


class LaunchTests(TestCase):
    def setUp(self):
        call_command("load_example", stdout=io.StringIO())
        self.activity = Activity.objects.get(script__language="r")

    def launch(self, teacher):
        from .lti import CUSTOM_CLAIM

        ml = mock.Mock()
        ml.get_launch_data.return_value = {
            "iss": "https://moodle.example", "sub": "7", CUSTOM_CLAIM: {"activity": str(self.activity.pk)}
        }
        ml.is_deep_link_launch.return_value = False
        ml.is_resource_launch.return_value = True
        ml.check_teacher_access.return_value = teacher
        ml.check_teaching_assistant_access.return_value = False
        ml.check_staff_access.return_value = False
        with mock.patch("tool.lti._message_launch", return_value=ml), mock.patch("tool.lti.run_generation") as run:
            resp = self.client.post(reverse("lti:launch"))
        return resp, run

    def test_teacher_goes_to_class_page_without_a_dataset(self):
        resp, run = self.launch(teacher=True)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/class/", resp["Location"])
        self.assertFalse(Generation.objects.filter(activity=self.activity).exists())
        run.assert_not_called()

    def test_student_lands_on_preparing_page_without_waiting_for_the_run(self):
        resp, run = self.launch(teacher=False)
        self.assertIn("/view/", resp["Location"])
        self.assertEqual(Generation.objects.get(activity=self.activity).status, Generation.PENDING)
        run.assert_not_called()

    def test_teacher_launch_hides_their_old_dataset_from_the_class(self):
        from .keys import student_generations

        Generation.objects.create(
            activity=self.activity, issuer="https://moodle.example", subject="7", seed=1, student_key="k"
        )
        self.launch(teacher=True)
        self.assertEqual(list(student_generations(self.activity)), [])


class DeepLinkPickerTests(TestCase):
    def setUp(self):
        from allauth.account.models import EmailAddress
        from django.contrib.auth import get_user_model

        User = get_user_model()
        self.mine = User.objects.create_user("me", "teacher@uni.example", "x")
        self.theirs = User.objects.create_user("them", "other@uni.example", "x")
        EmailAddress.objects.create(user=self.mine, email="teacher@uni.example", verified=True, primary=True)
        EmailAddress.objects.create(user=self.theirs, email="other@uni.example", verified=True, primary=True)
        call_command("load_example", stdout=io.StringIO())
        a = Activity.objects.first()
        Activity.objects.filter(pk=a.pk).update(owner=self.theirs)
        self.my_activity = Activity.objects.create(owner=self.mine, title="Mine", script=a.script)

    def picker(self, email):
        ml = mock.Mock()
        ml.get_launch_data.return_value = {"iss": "i", "sub": "1", "email": email}
        ml.is_deep_link_launch.return_value = True
        ml.check_teacher_access.return_value = True
        ml.get_launch_id.return_value = "launch-1"
        with mock.patch("tool.lti._message_launch", return_value=ml):
            return self.client.post(reverse("lti:launch"))

    def test_picker_lists_only_the_teachers_own_activities(self):
        resp = self.picker("Teacher@uni.example")
        self.assertEqual(list(resp.context["activities"]), [self.my_activity])

    def test_unverified_email_lists_nothing(self):
        from allauth.account.models import EmailAddress

        EmailAddress.objects.filter(user=self.mine).update(verified=False)
        self.assertEqual(list(self.picker("teacher@uni.example").context["activities"]), [])

    def test_no_email_lists_nothing_and_offers_a_code(self):
        resp = self.picker("")
        self.assertEqual(list(resp.context["activities"]), [])
        self.assertContains(resp, "Use an activity code")


@override_settings(ACCOUNT_EMAIL_VERIFICATION="optional")
class AccountEmailTests(TestCase):
    def test_signup_sends_a_styled_verification_email(self):
        from django.core import mail

        self.client.post(
            reverse("account_signup"),
            {"email": "new@uni.example", "password1": "Xyzzy-12345!", "password2": "Xyzzy-12345!"},
        )
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["new@uni.example"])
        self.assertEqual(msg.subject, "edurandom: Confirm your email address")
        self.assertIn("/accounts/confirm-email/", msg.body)
        html, mimetype = msg.alternatives[0]
        self.assertEqual(mimetype, "text/html")
        self.assertIn("Confirm my email", html)

    def test_password_reset_email_has_a_link(self):
        from django.contrib.auth import get_user_model
        from django.core import mail

        get_user_model().objects.create_user("t", "t@uni.example", "x")
        self.client.post(reverse("account_reset_password"), {"email": "t@uni.example"})
        self.assertEqual(mail.outbox[0].subject, "edurandom: Reset your password")
        self.assertIn("/accounts/password/reset/key/", mail.outbox[0].body)


class VerifyEmailNoticeTests(TestCase):
    def setUp(self):
        from allauth.account.models import EmailAddress
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_user("t", "t@uni.example", "x")
        self.address = EmailAddress.objects.create(user=self.user, email="t@uni.example", primary=True)
        self.client.force_login(self.user)

    @override_settings(ACCOUNT_EMAIL_VERIFICATION="optional")
    def test_unverified_educator_is_offered_a_link(self):
        resp = self.client.get(reverse("dashboard"))
        self.assertContains(resp, "Send verification link")

    @override_settings(ACCOUNT_EMAIL_VERIFICATION="optional")
    def test_sending_the_link_emails_it(self):
        from django.core import mail

        self.client.post(reverse("account_email"), {"email": "t@uni.example", "action_send": ""})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/confirm-email/", mail.outbox[0].body)

    @override_settings(ACCOUNT_EMAIL_VERIFICATION="optional")
    def test_verified_educator_sees_no_notice(self):
        self.address.verified = True
        self.address.save()
        self.assertNotContains(self.client.get(reverse("dashboard")), "Send verification link")

    @override_settings(ACCOUNT_EMAIL_VERIFICATION="optional")
    def test_account_without_an_address_row_gets_one(self):
        self.address.delete()
        self.assertContains(self.client.get(reverse("dashboard")), "Send verification link")

    @override_settings(ACCOUNT_EMAIL_VERIFICATION="none")
    def test_no_notice_when_the_site_cant_send_email(self):
        self.assertNotContains(self.client.get(reverse("dashboard")), "Send verification link")
