"""File sets: ready-made files handed out one variant per student.

A teacher uploads one zip with a folder per variant:

    variant-01/data.csv
    variant-01/README.md        (optional, shown as instructions)
    variant-01/key/answers.csv  (answer key, teachers only)
    variant-02/...

Each student who opens the activity gets the next variant in turn and keeps
it. Students' GeneratedFile rows point at the variant's stored files, so
downloads, the class table, answer keys and the dataset zip work exactly as
they do for scripts.
"""

import re
import zipfile
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction

from .models import PREVIEW_ISSUER, Activity, FileSet, GeneratedFile, Generation, Variant, VariantFile

# Things zip tools add that nobody means to hand out.
JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
JUNK_DIRS = {"__MACOSX"}
MAX_PATH = 255


@dataclass
class ParsedVariant:
    name: str
    files: list = field(default_factory=list)  # (path inside the variant, ZipInfo)

    @property
    def size(self):
        return sum(info.file_size for _, info in self.files)


def _natural_key(name):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def _is_junk(parts):
    return any(p in JUNK_DIRS for p in parts) or parts[-1] in JUNK_NAMES or parts[-1].startswith("._")


def _safe_parts(name):
    """The path's parts, or None if it tries to leave the zip (absolute,
    drive letters, .. and the like)."""
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or "\x00" in name:
        return None
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return parts


def parse_zip(upload):
    """Check an uploaded zip and return (ZipFile, [ParsedVariant]) in hand-out order.

    Raises ValidationError with a message for the teacher if anything is off.
    """
    if upload.size > settings.EDURANDOM_MAX_FILESET_ZIP_BYTES:
        mb = settings.EDURANDOM_MAX_FILESET_ZIP_BYTES // (1024 * 1024)
        raise ValidationError(f"The zip can be at most {mb} MB.")
    try:
        zf = zipfile.ZipFile(upload)
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValidationError("That isn't a zip file we can read.") from exc

    entries = []
    for info in infos:
        if info.is_dir():
            continue
        parts = _safe_parts(info.filename.rstrip("/"))
        if parts is None:
            raise ValidationError(f"The zip contains a file outside its folders ({info.filename}), so it can't be used.")
        if _is_junk(parts):
            continue
        if info.flag_bits & 0x1:
            raise ValidationError("The zip is password-protected. Upload one without a password.")
        entries.append((parts, info))

    if not entries:
        raise ValidationError("The zip is empty.")
    if len(entries) > settings.EDURANDOM_MAX_FILESET_FILES:
        raise ValidationError(f"The zip has {len(entries)} files; the limit is {settings.EDURANDOM_MAX_FILESET_FILES}.")
    total = sum(info.file_size for _, info in entries)
    if total > settings.EDURANDOM_MAX_FILESET_BYTES:
        mb = settings.EDURANDOM_MAX_FILESET_BYTES // (1024 * 1024)
        raise ValidationError(f"Unzipped, the files come to more than {mb} MB, which is the limit.")

    # Zipping a folder (rather than its contents) wraps everything in one
    # more folder. Drop it if there are variant folders underneath.
    tops = {parts[0] for parts, _ in entries}
    if (
        len(tops) == 1
        and all(len(parts) >= 3 for parts, _ in entries)
        and not any(parts[1] == "key" for parts, _ in entries)  # That's a variant's own key/ folder.
    ):
        entries = [(parts[1:], info) for parts, info in entries]

    loose = [parts[0] for parts, _ in entries if len(parts) == 1]
    if loose:
        raise ValidationError(
            f"Put every file inside a variant folder (variant-01/, variant-02/, and so on). "
            f"These are at the top of the zip: {', '.join(sorted(loose)[:5])}."
        )

    variants = {}
    for parts, info in entries:
        name, path = parts[0], "/".join(parts[1:])
        if len(name) > 100 or len(path) > MAX_PATH:
            raise ValidationError(f"The name {name}/{path} is too long.")
        variants.setdefault(name, ParsedVariant(name)).files.append((path, info))

    if len(variants) > settings.EDURANDOM_MAX_FILESET_VARIANTS:
        raise ValidationError(
            f"The zip has {len(variants)} variant folders; the limit is {settings.EDURANDOM_MAX_FILESET_VARIANTS}."
        )
    ordered = [variants[k] for k in sorted(variants, key=_natural_key)]
    for v in ordered:
        if len(v.files) > settings.EDURANDOM_MAX_OUTPUT_FILES:
            raise ValidationError(
                f"{v.name}/ has {len(v.files)} files; each variant can have at most {settings.EDURANDOM_MAX_OUTPUT_FILES}."
            )
        if v.size > settings.EDURANDOM_MAX_OUTPUT_BYTES:
            mb = settings.EDURANDOM_MAX_OUTPUT_BYTES // (1024 * 1024)
            raise ValidationError(f"{v.name}/ is bigger than {mb} MB, the limit for one variant.")
        if all(path.startswith("key/") for path, _ in v.files):
            raise ValidationError(f"{v.name}/ only has answer-key files, so students would get nothing.")
        v.files.sort(key=lambda item: item[0])
    return zf, ordered


def _read_member(zf, info):
    # Read no more than the zip says the file holds, in case it lies.
    with zf.open(info) as fh:
        data = fh.read(info.file_size + 1)
    if len(data) > info.file_size:
        raise ValidationError(f"{info.filename} is damaged.")
    return data


def save_file_set(owner, name, description, zf, parsed):
    """Store the checked zip as a FileSet with its variants and files."""
    file_set = FileSet.objects.create(owner=owner, name=name, description=description)
    for position, pv in enumerate(parsed):
        variant = Variant.objects.create(file_set=file_set, name=pv.name, position=position)
        for path, info in pv.files:
            data = _read_member(zf, info)
            vf = VariantFile(variant=variant, path=path, size=len(data), is_key=path.startswith("key/"))
            vf.file.save(path, ContentFile(data), save=True)
    return file_set


def _next_variant(activity):
    """Round robin: the variant after the one the latest student got."""
    variants = list(activity.file_set.variants.all())
    if not variants:
        return None
    given = (
        activity.generations.exclude(issuer=PREVIEW_ISSUER).exclude(variant=None).count()
    )
    return variants[given % len(variants)]


def hand_out_variant(generation: Generation) -> Generation:
    """Give this student a variant (if they don't have one) and its files."""
    with transaction.atomic():
        # Lock the activity so two students opening it at once get different variants.
        activity = Activity.objects.select_for_update().select_related("file_set").get(pk=generation.activity_id)
        generation.refresh_from_db()
        variant = generation.variant
        if variant is None or variant.file_set_id != activity.file_set_id:
            variant = _next_variant(activity)
        if variant is None:
            generation.status = Generation.FAILED
            generation.log = "This file set has no variants."
            generation.save()
            return generation
        generation.files.all().delete()
        for vf in variant.files.all():
            gf = GeneratedFile(generation=generation, path=vf.path, size=vf.size, is_key=vf.is_key)
            gf.file.name = vf.file.name  # Same stored object; nothing is copied.
            gf.save()
        generation.variant = variant
        generation.status = Generation.READY
        generation.log = ""
        generation.duration_seconds = 0
        generation.save()
    return generation
