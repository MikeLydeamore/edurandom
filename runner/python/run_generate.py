"""edurandom Python harness.

Usage: python run_generate.py <script.py> <input.json> <outdir>

Loads the educator's script, seeds Python's random module (and NumPy's global
generator, if NumPy is installed), then calls
    generate(seed, student, params, outdir)
with values read from input.json. The script writes its files into outdir.
"""

import importlib.util
import json
import random
import sys
from pathlib import Path


def main(argv):
    if len(argv) != 4:
        sys.exit("usage: run_generate.py <script.py> <input.json> <outdir>")
    script_path, input_path, outdir = argv[1], argv[2], argv[3]
    data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    seed = int(data["seed"])

    random.seed(seed)
    try:
        import numpy

        numpy.random.seed(seed)
    except ImportError:
        pass

    spec = importlib.util.spec_from_file_location("educator_script", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    generate = getattr(module, "generate", None)
    if not callable(generate):
        sys.exit("The script must define a function generate(seed, student, params, outdir).")

    generate(seed=seed, student=data.get("student") or {}, params=data.get("params") or {}, outdir=outdir)


if __name__ == "__main__":
    main(sys.argv)
