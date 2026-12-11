"""Create the example script and an activity that uses it.

    python manage.py load_example
"""

from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand

from tool.models import Activity, Script

EXAMPLE = Path(settings.BASE_DIR) / "examples" / "linear-regression" / "generate.R"


class Command(BaseCommand):
    help = "Load the example linear-regression script and an activity that uses it."

    def handle(self, *args, **options):
        script = Script.objects.filter(name="Linear regression example").first()
        if script is None:
            script = Script(name="Linear regression example", description="Each student gets x and y for a regression.")
            with EXAMPLE.open("rb") as fh:
                script.source.save("generate.R", File(fh), save=True)
        activity, created = Activity.objects.get_or_create(
            title="Regression dataset (example)", script=script, defaults={"params": {"n": 50}}
        )
        verb = "Created" if created else "Found existing"
        self.stdout.write(self.style.SUCCESS(f"{verb} activity '{activity.title}' ({activity.pk})."))
