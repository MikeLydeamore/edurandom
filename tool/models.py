import json
import secrets
import uuid

from django.conf import settings
from django.db import models

PREVIEW_ISSUER = "edurandom:preview"


def script_upload_path(instance, filename):
    return f"{settings.UPLOAD_PREFIX}scripts/{uuid.uuid4().hex}/{filename}"


def generated_upload_path(instance, filename):
    gen = instance.generation
    return f"{settings.UPLOAD_PREFIX}generated/{gen.activity_id}/{gen.seed}/{instance.path}"


def new_secret():
    return secrets.token_hex(32)


class Script(models.Model):
    """An educator's data-generating script.

    The file must define generate(seed, student, params, outdir) and write its
    files into outdir. Files under outdir/key/ are only shown to instructors.
    """

    LANGUAGE_R = "r"
    LANGUAGE_PYTHON = "python"
    LANGUAGES = [(LANGUAGE_R, "R"), (LANGUAGE_PYTHON, "Python")]
    EXTENSIONS = {LANGUAGE_R: ".r", LANGUAGE_PYTHON: ".py"}

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="scripts"
    )
    name = models.CharField(max_length=200)
    language = models.CharField(max_length=10, choices=LANGUAGES, default=LANGUAGE_R)
    source = models.FileField(upload_to=script_upload_path, help_text="An .R or .py file that defines generate().")
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Activity(models.Model):
    """One use of a script in a course, e.g. "Dataset for Assignment 2".

    The secret is mixed into every student's seed, so two activities give the
    same student different data. Reuse one activity in several Moodle links if
    you want the same data across weeks.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="activities"
    )
    title = models.CharField(max_length=200)
    script = models.ForeignKey(Script, on_delete=models.PROTECT, related_name="activities")
    params = models.JSONField(default=dict, blank=True, help_text='Passed to generate() as params, e.g. {"n": 100}.')
    secret = models.CharField(max_length=64, default=new_secret, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "activities"

    def __str__(self):
        return self.title

    def params_json(self):
        return json.dumps(self.params or {})


class Generation(models.Model):
    """The files generated for one student in one activity."""

    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"
    STATUSES = [(s, s.title()) for s in (PENDING, RUNNING, READY, FAILED)]

    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="generations")
    # Who this is for, as the LMS identifies them. issuer is the Moodle site,
    # subject is Moodle's internal user id (the LTI "sub" claim).
    issuer = models.CharField(max_length=255)
    subject = models.CharField(max_length=255)
    seed = models.BigIntegerField()
    student_key = models.CharField(max_length=32)
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING)
    log = models.TextField(blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["activity", "issuer", "subject"], name="one_generation_per_student"),
        ]

    def __str__(self):
        return f"{self.activity} / {self.student_key}"

    @property
    def is_preview(self):
        return self.issuer == PREVIEW_ISSUER

    def student_files(self):
        return [f for f in self.files.all() if not f.is_key]

    def key_files(self):
        return [f for f in self.files.all() if f.is_key]

    def readme(self):
        return next((f for f in self.files.all() if f.path == "README.md"), None)


class GeneratedFile(models.Model):
    generation = models.ForeignKey(Generation, on_delete=models.CASCADE, related_name="files")
    path = models.CharField(max_length=255, help_text="Path relative to outdir, e.g. data.csv or key/answers.csv")
    file = models.FileField(upload_to=generated_upload_path, max_length=500)
    size = models.BigIntegerField(default=0)
    is_key = models.BooleanField(default=False)

    class Meta:
        ordering = ["path"]

    def __str__(self):
        return self.path
