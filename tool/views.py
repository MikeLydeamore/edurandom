"""Pages students and teachers see after an LTI launch.

Students aren't Django users, so access works through signed links: the launch
view hands the browser a token that says "this browser may see generation N",
and each download link is its own short-lived signed token. A student only ever
receives tokens for their own non-key files.
"""

import posixpath
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .bundles import bundle_response
from .keys import answer_keys_csv, class_rows, file_link
from .models import Activity, GeneratedFile, Generation
from .rendering import render_markdown
from .runner import run_generation

# A run that has said "running" for longer than this died with its request
# (the function limit is 120 seconds), so another request may take it over.
STALE_RUN = timedelta(seconds=180)


def _load(token, salt):
    try:
        return signing.loads(token, salt=salt, max_age=settings.EDURANDOM_LINK_MAX_AGE_SECONDS)
    except signing.BadSignature as exc:  # Also covers expired links.
        raise Http404("This link has expired. Open the activity from Moodle again.") from exc


def home(request):
    return render(request, "tool/home.html", {"register_url": request.build_absolute_uri(reverse("lti:register"))})


@xframe_options_exempt
def generation_page(request, token):
    data = _load(token, "generation")
    generation = get_object_or_404(
        Generation.objects.select_related("activity").prefetch_related("files"), pk=data["g"]
    )
    is_instructor = bool(data.get("i"))
    readme = generation.readme()
    context = {
        "generation": generation,
        "activity": generation.activity,
        "files": [file_link(f) for f in generation.student_files() if f.path != "README.md"],
        "readme": render_markdown(readme.file.open("rb").read().decode("utf-8", "replace")) if readme else "",
        "is_instructor": is_instructor,
        "token": token,
    }
    if is_instructor:
        context["key_files"] = [file_link(f) for f in generation.key_files()]
        context["class_token"] = signing.dumps({"a": str(generation.activity_id)}, salt="class")
    return render(request, "tool/generation.html", context)


@csrf_exempt  # The signed token is the credential, and the page is in a cross-site iframe.
@xframe_options_exempt
@require_POST
def generation_run(request, token):
    """Run the script for this generation, if nobody else is, and report its status.

    The "preparing" page calls this so the student sees a spinner straight away
    instead of a blank frame while the script runs.
    """
    data = _load(token, "generation")
    now = timezone.now()
    claimed = (
        Generation.objects.filter(pk=data["g"])
        .filter(Q(status=Generation.PENDING) | Q(status=Generation.RUNNING, updated_at__lt=now - STALE_RUN))
        .update(status=Generation.RUNNING, updated_at=now)
    )
    generation = get_object_or_404(Generation.objects.select_related("activity"), pk=data["g"])
    if claimed:
        generation = run_generation(generation)
    return JsonResponse({"status": generation.status})


@xframe_options_exempt
def class_page(request, token):
    data = _load(token, "class")
    activity = get_object_or_404(Activity.objects.select_related("script", "file_set"), pk=data["a"])
    return render(
        request, "tool/class.html", {"activity": activity, "rows": class_rows(activity), "token": token}
    )


@xframe_options_exempt
def class_keys(request, token):
    data = _load(token, "class")
    activity = get_object_or_404(Activity, pk=data["a"])
    response = HttpResponse(answer_keys_csv(activity), content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="answer-keys-{activity.pk}.csv"'
    return response


@xframe_options_exempt
def class_bundle(request, token):
    data = _load(token, "class")
    return bundle_response(get_object_or_404(Activity, pk=data["a"]))


@xframe_options_exempt
def download(request, token):
    data = _load(token, "download")
    f = get_object_or_404(GeneratedFile, pk=data["f"])
    return serve_stored(f.file, f.path)


def serve_stored(fieldfile, path):
    """Download a stored file, named after the last part of path."""
    filename = posixpath.basename(path)
    if settings.USE_S3:
        # Send the browser straight to the private bucket with a link that
        # expires in a few minutes. Vercel can't return bodies over 4.5 MB, and
        # this keeps big files off the app entirely.
        disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
        return HttpResponseRedirect(
            fieldfile.storage.url(fieldfile.name, parameters={"ResponseContentDisposition": disposition})
        )
    return FileResponse(fieldfile.open("rb"), as_attachment=True, filename=filename)
