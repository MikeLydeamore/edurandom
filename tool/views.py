"""Pages students and teachers see after an LTI launch.

Students aren't Django users, so access works through signed links: the launch
view hands the browser a token that says "this browser may see generation N",
and each download link is its own short-lived signed token. A student only ever
receives tokens for their own non-key files.
"""

import posixpath
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_exempt

from .bundles import bundle_response
from .keys import answer_keys_csv, class_rows, file_link
from .models import Activity, GeneratedFile, Generation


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
        "readme": readme.file.open("rb").read().decode("utf-8", "replace") if readme else "",
        "is_instructor": is_instructor,
    }
    if is_instructor:
        context["key_files"] = [file_link(f) for f in generation.key_files()]
        context["class_token"] = signing.dumps({"a": str(generation.activity_id)}, salt="class")
    return render(request, "tool/generation.html", context)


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
