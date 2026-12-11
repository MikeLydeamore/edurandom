"""Pages for signed-in educators: their scripts, activities, previews and answer keys."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .forms import ActivityForm, PreviewForm, ScriptForm
from .keys import answer_keys_csv, class_rows, file_link
from .models import PREVIEW_ISSUER, Activity, Generation, Script
from .runner import run_generation

PREVIEW_LINES = 12


@login_required
def dashboard(request):
    return render(
        request,
        "tool/dashboard.html",
        {
            "scripts": Script.objects.filter(owner=request.user).order_by("-created_at"),
            "activities": Activity.objects.filter(owner=request.user).select_related("script").order_by("-created_at"),
        },
    )


@login_required
def script_new(request):
    form = ScriptForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        script = form.save(commit=False)
        script.owner = request.user
        script.save()
        messages.success(request, f"Uploaded {script.name}. Now create an activity to try it.")
        return redirect("script_detail", pk=script.pk)
    return render(request, "tool/script_form.html", {"form": form})


@login_required
def script_detail(request, pk):
    script = get_object_or_404(Script, pk=pk, owner=request.user)
    with script.source.open("rb") as fh:
        source = fh.read().decode("utf-8", "replace")
    return render(
        request,
        "tool/script_detail.html",
        {"script": script, "source": source, "activities": script.activities.order_by("-created_at")},
    )


@login_required
def activity_new(request):
    initial = {}
    if request.GET.get("script"):
        initial["script"] = request.GET["script"]
        script = Script.objects.filter(pk=request.GET["script"], owner=request.user).first()
        if script:
            initial["title"] = script.name
    form = ActivityForm(request.POST or None, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        activity = form.save(commit=False)
        activity.owner = request.user
        activity.save()
        messages.success(request, "Activity created. Preview a student's data below.")
        return redirect("activity_detail", pk=activity.pk)
    return render(request, "tool/activity_form.html", {"form": form})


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
    activity = get_object_or_404(Activity.objects.select_related("script"), pk=pk, owner=request.user)
    preview = None
    preview_form = PreviewForm(request.POST or None)
    if request.method == "POST" and preview_form.is_valid():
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

