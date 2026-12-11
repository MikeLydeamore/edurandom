import csv
import io
import shutil
import tempfile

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
        self.activity = Activity.objects.get()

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
        self.activity = Activity.objects.get()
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

    def test_jwks_endpoint(self):
        self.assertEqual(self.client.get(reverse("lti:jwks")).json(), {"keys": []})
