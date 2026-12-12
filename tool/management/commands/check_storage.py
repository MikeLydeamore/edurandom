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
            raise CommandError(
                f"File storage ({where}) is not working: {type(exc).__name__}: {exc}{self._s3_details(body)}"
            ) from exc
        if not ok:
            raise CommandError(f"File storage ({where}) returned different bytes than were written.")
        self.stdout.write(f"File storage OK: {where}.")

    def _s3_details(self, body):
        """Say more than a bare 403, without printing any secret.

        A HEAD request's error has no body, so try a plain PUT, whose error
        names the problem (InvalidAccessKeyId, SignatureDoesNotMatch,
        AccessDenied, NoSuchBucket). Also show the endpoint host and the
        lengths of the keys: R2 access key ids are 32 characters and secrets 64.
        """
        if not settings.USE_S3:
            return ""
        opts = settings.STORAGES["default"]["OPTIONS"]
        lines = [
            f"endpoint: {opts['endpoint_url']}",
            f"access key id: {len(opts['access_key'])} characters, secret: {len(opts['secret_key'])} characters",
        ]
        try:
            client = default_storage.connection.meta.client
            key = f"{settings.UPLOAD_PREFIX}healthcheck/put-{body.decode()}.txt"
            client.put_object(Bucket=settings.S3_BUCKET, Key=key, Body=body)
            client.delete_object(Bucket=settings.S3_BUCKET, Key=key)
            lines.append("a plain PUT and DELETE worked")
        except Exception as exc:
            error = getattr(exc, "response", {}).get("Error", {})
            lines.append(f"PUT failed: {error.get('Code', type(exc).__name__)}: {error.get('Message', exc)}")
        return "\n  " + "\n  ".join(lines)
