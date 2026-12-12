"""One zip with every student's files, for teachers.

The zip has a folder per student (named after them when Moodle shares names,
otherwise after their Moodle user id), each holding exactly what that student
got plus their key/ files, and at the top level students.csv (which folder is
whom) and answer-keys.csv.

Vercel can't return a body over 4.5 MB, so with object storage the zip is
written to the bucket and the teacher's browser is sent there with a
short-lived link, the same way single downloads work.
"""

import csv
import io
import posixpath
import re
import tempfile
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from django.conf import settings
from django.core.files import File
from django.core.files.storage import default_storage
from django.http import FileResponse, HttpResponseRedirect
from django.utils import timezone
from django.utils.text import slugify

from .keys import answer_keys_csv, student_generations
from .models import Generation

FETCH_THREADS = 8
FETCH_BATCH = 32
# Older bundles of the same activity are removed once they're this old; a
# browser follows the redirect within seconds.
STALE_BUNDLE = timezone.timedelta(minutes=15)


def _folder_name(gen, used):
    label = slugify(gen.student_name)[:60]
    subject = re.sub(r"[^A-Za-z0-9_.-]", "_", gen.subject)[:40] or "unknown"
    base = f"{label}-{subject}" if label else f"user-{subject}"
    name, n = base, 2
    while name in used:
        name, n = f"{base}-{n}", n + 1
    used.add(name)
    return name


def _read(f):
    with f.file.open("rb") as fh:
        return fh.read()


def write_bundle(activity, out):
    """Write the zip for this activity into the binary file object out."""
    gens = [g for g in student_generations(activity) if g.status == Generation.READY]
    index = io.StringIO()
    writer = csv.writer(index)
    with_variant = bool(activity.file_set_id)
    writer.writerow(
        ["folder", "name", "moodle_user_id", "student_key", "seed"] + (["variant"] if with_variant else [])
    )
    used = set()
    jobs = []  # (zip path, GeneratedFile)
    for gen in gens:
        folder = _folder_name(gen, used)
        writer.writerow(
            [folder, gen.student_name, gen.subject, gen.student_key, gen.seed]
            + ([gen.variant.name if gen.variant else ""] if with_variant else [])
        )
        for f in gen.files.all():
            jobs.append((posixpath.join(folder, f.path), f))

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("students.csv", index.getvalue())
        zf.writestr("answer-keys.csv", answer_keys_csv(activity))
        # Fetch from storage a few at a time in parallel (each is a round trip
        # to the bucket), but write to the zip in order.
        with ThreadPoolExecutor(FETCH_THREADS) as pool:
            for start in range(0, len(jobs), FETCH_BATCH):
                batch = jobs[start : start + FETCH_BATCH]
                for (path, _), data in zip(batch, pool.map(lambda job: _read(job[1]), batch)):
                    zf.writestr(path, data)
    return len(gens)


def bundle_response(activity):
    filename = f"{slugify(activity.title) or 'activity'}-datasets.zip"
    tmp = tempfile.TemporaryFile(prefix="edurandom-bundle-")
    write_bundle(activity, tmp)
    tmp.seek(0)
    if not settings.USE_S3:
        return FileResponse(tmp, as_attachment=True, filename=filename, content_type="application/zip")

    prefix = f"{settings.UPLOAD_PREFIX}bundles/{activity.pk}/"
    with tmp:
        name = default_storage.save(f"{prefix}{uuid.uuid4().hex}/{filename}", File(tmp))
    _remove_stale_bundles(prefix, keep=name)
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return HttpResponseRedirect(
        default_storage.url(name, parameters={"ResponseContentDisposition": disposition})
    )


def _remove_stale_bundles(prefix, keep):
    cutoff = timezone.now() - STALE_BUNDLE
    try:
        dirs, _ = default_storage.listdir(prefix)
        for d in dirs:
            _, files = default_storage.listdir(f"{prefix}{d}/")
            for f in files:
                path = f"{prefix}{d}/{f}"
                if path != keep and default_storage.get_modified_time(path) < cutoff:
                    default_storage.delete(path)
    except Exception:  # noqa: BLE001 - tidying up must never break a download
        pass
