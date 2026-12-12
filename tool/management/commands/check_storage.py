"""Check that file storage works: write, read back and delete a small file.

vercel-build.sh runs this on every deploy, so a wrong bucket name, endpoint or
key fails the build (and the old version stays live) instead of failing the
first student who opens an activity.
"""

import uuid

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Write, read back and delete a test file in the configured file storage."

    def handle(self, *args, **options):
        where = f"bucket {settings.S3_BUCKET!r}" if settings.USE_S3 else f"local folder {settings.MEDIA_ROOT}"
        body = uuid.uuid4().hex.encode()
        name = f"{settings.UPLOAD_PREFIX}healthcheck/{body.decode()}.txt"
        try:
            saved = default_storage.save(name, ContentFile(body))
            with default_storage.open(saved, "rb") as fh:
                ok = fh.read() == body
            default_storage.delete(saved)
        except Exception as exc:
            raise CommandError(f"File storage ({where}) is not working: {type(exc).__name__}: {exc}") from exc
        if not ok:
            raise CommandError(f"File storage ({where}) returned different bytes than were written.")
        self.stdout.write(f"File storage OK: {where}.")
