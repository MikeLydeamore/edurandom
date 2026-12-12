"""Pages for signed-in educators: their scripts, activities, previews and answer keys."""

from django.contrib import messages
from pathlib import Path

from allauth.account.models import EmailAddress

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.files import File
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .bundles import bundle_response
from .filesets import save_file_set
from .forms import ActivityForm, FileSetForm, PackagesForm, PreviewForm, ScriptForm
from .keys import answer_keys_csv, class_rows, file_link
from .models import PREVIEW_ISSUER, Activity, FileSet, Generation, Script, VariantFile
from .packages import ensure_script_packages
from .runner import run_generation
from .views import serve_stored

PREVIEW_LINES = 12

EXAMPLES = Path(settings.BASE_DIR) / "examples"
STARTERS = {
    "r": {
        "name": "Regression starter (R)",
        "path": EXAMPLES / "linear-regression" / "generate.R",
        "description": "Each student gets their own x and y with a different true slope. The answer key has the true and fitted slope.",
    },
    "python": {
        "name": "Regression starter (Python)",
        "path": EXAMPLES / "linear-regression-python" / "generate.py",
        "description": "Each student gets their own x and y with a different true slope. The answer key has the true slope.",
    },
}


@login_required
def dashboard(request):
    return render(
        request,
        "tool/dashboard.html",
        {
            "scripts": Script.objects.filter(owner=request.user).order_by("-created_at"),
            "file_sets": FileSet.objects.filter(owner=request.user).order_by("-created_at"),
            "activities": Activity.objects.filter(owner=request.user)
            .select_related("script", "file_set")
            .order_by("-created_at"),
            "starters": STARTERS,
            "verify": _verify_prompt(request.user),
        },
    )


def _verify_prompt(user):
    """What the dashboard's "verify your email" notice needs, or None.

    Moodle's content picker finds a teacher's activities through a verified
    email address, so accounts without one are nudged to verify. Shown only
    when the site can send email (verification isn't "none")."""
    if settings.ACCOUNT_EMAIL_VERIFICATION == "none":
        return None
    addresses = list(EmailAddress.objects.filter(user=user))
    if not addresses and user.email:
        # Accounts made outside allauth (e.g. createsuperuser) have no
        # EmailAddress row yet, and allauth needs one to send the link.
        addresses = [EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=False)]
    if any(a.verified for a in addresses):
        return None
    unverified = sorted(addresses, key=lambda a: not a.primary)
    return {"email": unverified[0].email if unverified else ""}


@login_required
def script_new(request):
    form = ScriptForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        script = form.save(commit=False)
        script.owner = request.user
        script.save()
        messages.success(request, f"Uploaded {script.name}. Now create an activity to try it.")
        _install_packages(request, script)
        return redirect("script_detail", pk=script.pk)
    return render(request, "tool/script_form.html", {"form": form, "starters": STARTERS})


@login_required
@require_POST
def starter(request, language):
    """Copy a ready-made example script into the teacher's account, with an
    activity, so they can preview student data straight away."""
    spec = STARTERS.get(language)
    if spec is None:
        raise Http404
    script = Script(
        owner=request.user, name=spec["name"], language=language, description=spec["description"],
        packages=spec.get("packages", ""),
    )
    with spec["path"].open("rb") as fh:
        script.source.save(spec["path"].name, File(fh), save=True)
    activity = Activity.objects.create(
        owner=request.user, title=f"Regression dataset ({script.get_language_display()})", script=script, params={"n": 50}
    )
    messages.success(
        request,
        "Added the starter script and an activity that uses it. Press Preview to see one student's files, "
        "or open the script to read and copy it.",
    )
    return redirect("activity_detail", pk=activity.pk)


def _install_packages(request, script):
    note = ensure_script_packages(script)
    if note:
        (messages.warning if script.packages_missing else messages.info)(request, note)


@login_required
def script_detail(request, pk):
    script = get_object_or_404(Script, pk=pk, owner=request.user)
    packages_form = PackagesForm(request.POST or None, instance=script)
    if request.method == "POST" and packages_form.is_valid():
        packages_form.save()
        _install_packages(request, script)
        if not script.packages_missing:
            messages.success(request, "Packages saved.")
        return redirect("script_detail", pk=script.pk)
    with script.source.open("rb") as fh:
        source = fh.read().decode("utf-8", "replace")
    return render(
        request,
        "tool/script_detail.html",
        {
            "script": script,
            "source": source,
            "activities": script.activities.order_by("-created_at"),
            "packages_form": packages_form,
        },
    )


@login_required
def file_set_new(request):
    form = FileSetForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            file_set = save_file_set(
                request.user, form.cleaned_data["name"], form.cleaned_data["description"], form.zip, form.variants
            )
        except ValidationError as exc:
            form.add_error("archive", exc)
        else:
            count = len(form.variants)
            messages.success(request, f"Uploaded {file_set.name} with {count} variant{'s' if count != 1 else ''}. Now create an activity to use it.")
            return redirect("file_set_detail", pk=file_set.pk)
    return render(
        request,
        "tool/file_set_form.html",
        {
            "form": form,
            "max_zip_mb": settings.EDURANDOM_MAX_FILESET_ZIP_BYTES // (1024 * 1024),
            "max_variant_files": settings.EDURANDOM_MAX_OUTPUT_FILES,
        },
    )


def _variant_rows(file_set, activity=None):
    """Each variant with its files, and how many students have it."""
    rows = []
    for variant in file_set.variants.prefetch_related("files"):
        students = variant.generations.exclude(issuer=PREVIEW_ISSUER)
        if activity is not None:
            students = students.filter(activity=activity)
        rows.append({"variant": variant, "files": variant.files.all(), "students": students.count()})
    return rows


@login_required
def file_set_detail(request, pk):
    file_set = get_object_or_404(FileSet, pk=pk, owner=request.user)
    return render(
        request,
        "tool/file_set_detail.html",
        {
            "file_set": file_set,
            "variant_rows": _variant_rows(file_set),
            "activities": file_set.activities.order_by("-created_at"),
        },
    )


@login_required
def variant_file(request, pk):
    vf = get_object_or_404(VariantFile, pk=pk, variant__file_set__owner=request.user)
    return serve_stored(vf.file, vf.path)


@login_required
def activity_new(request):
    initial = {}
    for field, model in (("script", Script), ("file_set", FileSet)):
        if request.GET.get(field, "").isdigit():
            source = model.objects.filter(pk=request.GET[field], owner=request.user).first()
            if source:
                initial[field] = source.pk
                initial["title"] = source.name
    form = ActivityForm(request.POST or None, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        activity = form.save(commit=False)
        activity.owner = request.user
        activity.save()
        messages.success(request, "Activity created. Preview a student's data below.")
        return redirect("activity_detail", pk=activity.pk)
    has_sources = (
        Script.objects.filter(owner=request.user).exists() or FileSet.objects.filter(owner=request.user).exists()
    )
    return render(request, "tool/activity_form.html", {"form": form, "has_sources": has_sources})


def _preview_files(generation):
    """File links plus the first few lines of each text file, for the preview."""
    out = []
    for f in generation.files.all():
        link = file_link(f)
        link["is_key"] = f.is_key
        if f.path.lower().endswith((".csv", ".txt", ".md", ".tsv", ".json")) and f.size < 5 * 1024 * 1024:
            with f.file.open("rb") as fh:
                lines = fh.read(64 * 1024).decode("utf-8", "replace").splitlines()
            link["head"] = "\n".join(lines[:PREVIEW_LINES])
            link["more"] = len(lines) > PREVIEW_LINES
        out.append(link)
    return out


@login_required
def activity_detail(request, pk):
    activity = get_object_or_404(Activity.objects.select_related("script", "file_set"), pk=pk, owner=request.user)
    preview = None
    preview_form = PreviewForm(request.POST or None)
    if activity.uses_file_set:
        preview_form = None
    elif request.method == "POST" and preview_form.is_valid():
        seed = preview_form.cleaned_data["seed"]
        generation, _ = Generation.objects.update_or_create(
            activity=activity,
            issuer=PREVIEW_ISSUER,
            subject=str(seed),
            defaults={"seed": seed, "student_key": f"preview-{seed}", "status": Generation.PENDING},
        )
        preview = run_generation(generation)
    return render(
        request,
        "tool/activity_detail.html",
        {
            "activity": activity,
            "preview_form": preview_form,
            "preview": preview,
            "preview_files": _preview_files(preview) if preview and preview.status == Generation.READY else [],
            "rows": class_rows(activity),
            "variant_rows": _variant_rows(activity.file_set, activity) if activity.uses_file_set else [],
        },
    )


@login_required
def activity_keys(request, pk):
    activity = get_object_or_404(Activity, pk=pk, owner=request.user)
    return _keys_response(activity)


def _keys_response(activity):
    response = HttpResponse(answer_keys_csv(activity), content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="answer-keys-{activity.pk}.csv"'
    return response



@login_required
def activity_bundle(request, pk):
    activity = get_object_or_404(Activity, pk=pk, owner=request.user)
    return bundle_response(activity)
