"""Turn Python values (from JSON) into R source code.

The runner hands seed, student and params to R by writing a small .R file,
so the R side needs no extra packages to read them.
"""

import json
import math
import re

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9._]*$")


def _string(s: str) -> str:
    # JSON string escapes (\" \\ \n \t \uXXXX) are also valid in R strings.
    return json.dumps(s, ensure_ascii=True)


def to_r(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return f"{value}L" if abs(value) < 2**31 else repr(float(value))
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Inf" if value > 0 else "-Inf"
        return repr(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if not isinstance(key, str) or not _NAME.match(key):
                raise ValueError(f"Parameter names must be simple R names, not {key!r}.")
            parts.append(f"`{key}` = {to_r(item)}")
        return f"list({', '.join(parts)})"
    if isinstance(value, (list, tuple)):
        scalar_types = {type(v) for v in value}
        if value and len(scalar_types) == 1 and scalar_types <= {int, float, str, bool}:
            return f"c({', '.join(to_r(v) for v in value)})"
        if value and scalar_types <= {int, float}:
            return f"c({', '.join(repr(float(v)) for v in value)})"
        return f"list({', '.join(to_r(v) for v in value)})"
    raise TypeError(f"Can't pass {type(value).__name__} to R.")
