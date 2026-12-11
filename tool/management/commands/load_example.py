"""Create the example script and an activity that uses it.

    python manage.py load_example
"""

from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand

from tool.models import Activity, Script

EXAMPLES = Path(settings.BASE_DIR) / "examples"
SCRIPTS = [
    ("Linear regression example", "r", EXAMPLES / "linear-regression" / "generate.R"),
    ("Linear regression example (Python)", "python", EXAMPLES / "linear-regression-python" / "generate.py"),
]


class Command(BaseCommand):
    help = "Load the example linear-regression script and an activity that uses it."

    def handle(self, *args, **options):
        # Give the examples to the first superuser, so they show on their dashboard.
        owner = get_user_model().objects.filter(is_superuser=True).order_by("pk").first()
        for name, language, path in SCRIPTS:
            script = Script.objects.filter(name=name).first()
            if script is None:
                script = Script(name=name, language=language, owner=owner, description="Each student gets x and y for a regression.")
                with path.open("rb") as fh:
                    script.source.save(path.name, File(fh), save=True)
            elif script.owner is None and owner is not None:
                script.owner = owner
                script.save()
                script.activities.filter(owner=None).update(owner=owner)
            title = "Regression dataset (example)" if language == "r" else "Regression dataset (Python example)"
            activity, created = Activity.objects.get_or_create(
                title=title, script=script, defaults={"params": {"n": 50}, "owner": owner}
            )
            verb = "Created" if created else "Found existing"
            self.stdout.write(self.style.SUCCESS(f"{verb} activity '{activity.title}' ({activity.pk})."))
