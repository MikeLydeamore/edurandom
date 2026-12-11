"""Pages students and teachers see after an LTI launch.

Students aren't Django users, so access works through signed links: the launch
view hands the browser a token that says "this browser may see generation N",
and each download link is its own short-lived signed token. A student only ever
receives tokens for their own non-key files.
"""

import posixpath

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.clickjacking import xframe_options_exempt

from .models import Activity, GeneratedFile, Generation


def _load(token, salt):
    try:
        return signing.loads(token, salt=salt, max_age=settings.EDURANDOM_LINK_MAX_AGE_SECONDS)
    except signing.BadSignature as exc:  # Also covers expired links.
        raise Http404("This link has expired. Open the activity from Moodle again.") from exc


def _file_link(f: GeneratedFile):
    return {"path": f.path, "size": f.size, "token": signing.dumps({"f": f.pk}, salt="download")}


def home(request):
    return render(request, "tool/home.html")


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
        "files": [_file_link(f) for f in generation.student_files() if f.path != "README.md"],
        "readme": readme.file.open("rb").read().decode("utf-8", "replace") if readme else "",
        "is_instructor": is_instructor,
    }
    if is_instructor:
        context["key_files"] = [_file_link(f) for f in generation.key_files()]
        context["class_token"] = signing.dumps({"a": str(generation.activity_id)}, salt="class")
    return render(request, "tool/generation.html", context)


@xframe_options_exempt
def class_page(request, token):
    data = _load(token, "class")
    activity = get_object_or_404(Activity.objects.select_related("script"), pk=data["a"])
    rows = []
    for gen in activity.generations.prefetch_related("files").order_by("created_at"):
        rows.append(
            {
                "generation": gen,
                "files": [_file_link(f) for f in gen.student_files()],
                "key_files": [_file_link(f) for f in gen.key_files()],
            }
        )
    return render(request, "tool/class.html", {"activity": activity, "rows": rows})


@xframe_options_exempt
def download(request, token):
    data = _load(token, "download")
    f = get_object_or_404(GeneratedFile, pk=data["f"])
    return FileResponse(f.file.open("rb"), as_attachment=True, filename=posixpath.basename(f.path))
