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


def variant_upload_path(instance, filename):
    variant = instance.variant
    return f"{settings.UPLOAD_PREFIX}filesets/{variant.file_set_id}/{variant.pk}/{instance.path}"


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
    packages = models.CharField(
        max_length=500,
        blank=True,
        help_text="Packages the script needs, separated by spaces or commas. Leave empty to detect them from library() or import lines.",
    )
    # Packages that couldn't be installed, and the installer's output.
    packages_missing = models.CharField(max_length=500, blank=True)
    packages_log = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    @property
    def package_list(self):
        return [p for p in self.packages.replace(",", " ").split() if p]


class FileSet(models.Model):
    """Ready-made files instead of a script: one folder of files per variant.

    Each student who opens an activity gets the next variant in turn and keeps
    it. Files under a variant's key/ folder are only shown to instructors.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="file_sets"
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Variant(models.Model):
    file_set = models.ForeignKey(FileSet, on_delete=models.CASCADE, related_name="variants")
    name = models.CharField(max_length=100, help_text="The folder name in the uploaded zip, e.g. variant-01.")
    position = models.PositiveIntegerField(help_text="Students get variants in this order, then it starts again.")

    class Meta:
        ordering = ["position"]
        constraints = [models.UniqueConstraint(fields=["file_set", "position"], name="one_variant_per_position")]

    def __str__(self):
        return self.name

    def student_files(self):
        return [f for f in self.files.all() if not f.is_key]

    def key_files(self):
        return [f for f in self.files.all() if f.is_key]


class VariantFile(models.Model):
    variant = models.ForeignKey(Variant, on_delete=models.CASCADE, related_name="files")
    path = models.CharField(max_length=255, help_text="Path inside the variant folder, e.g. data.csv or key/answers.csv")
    file = models.FileField(upload_to=variant_upload_path, max_length=500)
    size = models.BigIntegerField(default=0)
    is_key = models.BooleanField(default=False)

    class Meta:
        ordering = ["path"]

    def __str__(self):
        return self.path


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
    # An activity uses either a script or a file set, never both.
    script = models.ForeignKey(Script, null=True, blank=True, on_delete=models.PROTECT, related_name="activities")
    file_set = models.ForeignKey(
        FileSet, null=True, blank=True, on_delete=models.PROTECT, related_name="activities"
    )
    params = models.JSONField(default=dict, blank=True, help_text='Passed to generate() as params, e.g. {"n": 100}.')
    secret = models.CharField(max_length=64, default=new_secret, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "activities"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(script__isnull=False, file_set__isnull=True)
                | models.Q(script__isnull=True, file_set__isnull=False),
                name="activity_uses_script_or_file_set",
            ),
        ]

    def __str__(self):
        return self.title

    @property
    def source(self):
        """The script or file set this activity hands out."""
        return self.script or self.file_set

    @property
    def uses_file_set(self):
        return self.file_set_id is not None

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
    # The student's name as Moodle sent it at their latest launch, if Moodle
    # shares names with the tool. Only teachers see it.
    student_name = models.CharField(max_length=255, blank=True)
    seed = models.BigIntegerField()
    # For file-set activities: which variant this student was given.
    variant = models.ForeignKey(Variant, null=True, blank=True, on_delete=models.SET_NULL, related_name="generations")
    student_key = models.CharField(max_length=32)
    # Set when this person has opened the activity as a teacher. Teachers no
    # longer get a dataset, but ones made before that are kept out of the
    # class list, answer keys and zip.
    is_instructor = models.BooleanField(default=False)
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


class SandboxSnapshot(models.Model):
    """A prepared sandbox filesystem (R, Python and packages) that jobs start from.

    One row per recipe: when tool/sandbox.py's recipe changes, a new snapshot is
    built and the old one is deleted.
    """

    recipe_hash = models.CharField(max_length=64, unique=True)
    snapshot_id = models.CharField(max_length=128)
    region = models.CharField(max_length=16)
    # Everything installed (from the snapshot itself), and the extra packages
    # teachers asked for on top of the base recipe (kept across rebuilds).
    r_installed = models.JSONField(default=list, blank=True)
    py_installed = models.JSONField(default=list, blank=True)
    r_extra = models.JSONField(default=list, blank=True)
    py_extra = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.snapshot_id} ({self.region})"


class SandboxRun(models.Model):
    """One sandbox started for one script run. Used for the per-teacher daily cap
    and to see how much of the month's free allowance is used."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="sandbox_runs"
    )
    generation = models.ForeignKey(Generation, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    ok = models.BooleanField(default=False)
    duration_seconds = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
