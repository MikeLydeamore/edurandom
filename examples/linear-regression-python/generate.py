"""Example edurandom script in Python: each student gets their own regression dataset.

edurandom calls generate() once per student:
  seed    - an integer unique to this student and activity. Use it for all
            randomness (random.Random(seed), or numpy.random.default_rng(seed)).
  student - a dict; student["key"] is a stable pseudonymous id.
  params  - a dict of values the teacher set for this activity.
  outdir  - a folder (as a string). Everything written here goes to the
            student, except files under outdir/key/, which only teachers see.

Try it locally without edurandom:
  python -c "import generate, tempfile, os; d = tempfile.mkdtemp(); generate.generate(1, {'key': 'test'}, {}, d); print(os.listdir(d))"
"""

import csv
import random
from pathlib import Path


def generate(seed, student, params, outdir):
    rng = random.Random(seed)
    n = int(params.get("n", 50))
    out = Path(outdir)

    intercept = round(rng.uniform(1, 5), 1)
    slope = round(rng.uniform(0.5, 3), 2)
    rows = []
    for _ in range(n):
        x = round(rng.uniform(0, 10), 2)
        y = round(intercept + slope * x + rng.gauss(0, 2), 2)
        rows.append((x, y))

    with open(out / "data.csv", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["x", "y"])
        writer.writerows(rows)

    (out / "README.md").write_text(
        f"Your personal dataset is in data.csv.\n\nIt has {n} rows. "
        "Fit a simple linear regression of y on x and report the estimated slope.\n"
    )

    (out / "key").mkdir()
    with open(out / "key" / "answers.csv", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["student", "true_intercept", "true_slope"])
        writer.writerow([student["key"], intercept, slope])
