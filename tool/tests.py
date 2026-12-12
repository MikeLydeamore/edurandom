import csv
import io
import shutil
import tempfile
from unittest import mock

from django.core import signing
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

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
        self.assertContains(resp, "Answer key")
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
