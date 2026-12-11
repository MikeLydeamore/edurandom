"""How a student's identity becomes a seed.

The seed is a keyed hash (HMAC-SHA256) of the Moodle site and the student's
Moodle user id, keyed by the activity's secret. So:

* the same student always gets the same seed in the same activity,
* a student cannot work out a classmate's seed from their public user id,
* two activities give the same student different seeds.
"""

import hashlib
import hmac

from django.conf import settings

MAX_SEED = 2**31 - 1  # R's set.seed() takes a 32-bit signed integer.


def _hmac(key: str, issuer: str, subject: str) -> bytes:
    message = f"{issuer}\x1f{subject}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).digest()


def derive_seed(activity_secret: str, issuer: str, subject: str) -> int:
    digest = _hmac(activity_secret, issuer, subject)
    return int.from_bytes(digest[:4], "big") & MAX_SEED


def student_key(issuer: str, subject: str) -> str:
    """A stable pseudonymous id for the student, the same in every activity."""
    return _hmac(settings.STUDENT_KEY_SECRET, issuer, subject).hex()[:16]
