"""The class table and the combined answer-key CSV, shared by the teacher's
Moodle view and the educator dashboard."""

import csv
import io

from django.core import signing

from .models import PREVIEW_ISSUER, GeneratedFile


def file_link(f: GeneratedFile):
    return {"path": f.path, "size": f.size, "token": signing.dumps({"f": f.pk}, salt="download")}


def student_generations(activity):
    return (
        activity.generations.exclude(issuer=PREVIEW_ISSUER).exclude(is_instructor=True)
        .select_related("variant")
        .prefetch_related("files")
        .order_by("created_at")
    )


def class_rows(activity):
    return [
        {
            "generation": gen,
            "files": [file_link(f) for f in gen.student_files()],
            "key_files": [file_link(f) for f in gen.key_files()],
        }
        for gen in student_generations(activity)
    ]


def answer_keys_csv(activity) -> str:
    """One row per student per row of each key/*.csv file, with the student's
    Moodle user id, name (if Moodle shared it), key and seed (and variant, for
    file sets) in front."""
    fixed = ["moodle_user_id", "name", "student_key", "seed", "key_file"]
    if activity.file_set_id:
        fixed.insert(4, "variant")
    rows, extra = [], []
    for gen in student_generations(activity):
        for f in gen.key_files():
            if not f.path.lower().endswith(".csv"):
                continue
            with f.file.open("rb") as fh:
                reader = csv.DictReader(io.StringIO(fh.read().decode("utf-8", "replace")))
                for record in reader:
                    for col in reader.fieldnames or []:
                        if col not in extra and col not in fixed:
                            extra.append(col)
                    rows.append(
                        {"moodle_user_id": gen.subject, "name": gen.student_name, "student_key": gen.student_key, "seed": gen.seed,
                         "variant": gen.variant.name if gen.variant else "", "key_file": f.path, **{k: v for k, v in record.items() if k not in fixed}}
                    )
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fixed + extra, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()
