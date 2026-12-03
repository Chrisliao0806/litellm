"""Shows the Admin UI as TARS-LLM: renames LiteLLM in the packaged UI's text, swaps its favicon.

Runs in ``docker build`` against the compiled UI the official image ships
(``litellm/proxy/_experimental/out``); LiteLLM copies that directory to its runtime UI path at
startup, so patching it once is enough. For a local conda install, ``python rebrand.py`` patches
the UI of the LiteLLM it imports. Running it twice changes nothing the second time.

Only text a person reads is renamed. Left as they are:

- identifiers and keys (``LiteLLM_VerificationToken`` and the other table names, an unquoted
  object key such as ``{LiteLLM: ...}``, a property access ``.LiteLLM``), since renaming them
  breaks the bundle or what it reads from the API;
- the names in ``KEEP``, which the UI compares with values the proxy sends (a guardrail's
  ``ui_friendly_name``, a provider's display name in ``provider_create_fields.json``).

The logo is not here: ``UI_LOGO_PATH`` (set in the Dockerfile) serves it through ``/get_image``.
The build fails when nothing was renamed or the page title is still LiteLLM's, which is what a
LiteLLM upgrade that reshapes the UI bundle would otherwise do silently.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

BRAND = "TARS-LLM"
TEXT_SUFFIXES = (".html", ".js", ".txt", ".json")
KEEP = (
    "LiteLLM Content Filter",
    "LiteLLM Tool Permission Guardrail",
    "LiteLLM Gateway",
)
WORD = re.compile(r"(?<![A-Za-z0-9_$.,{])(?:🚅 )?LiteLLM(?![A-Za-z0-9_$])|(?<![A-Za-z0-9_$.,{])Litellm(?= )")
KEPT = re.compile("|".join(re.escape(name) for name in KEEP))
STALE_TITLE = "<title>LiteLLM Dashboard</title>"
FAVICON = Path(__file__).resolve().parent / "assets" / "favicon.ico"


def _ui_dir() -> Path:
    import litellm

    return Path(litellm.__file__).resolve().parent / "proxy" / "_experimental" / "out"


def _rename(text: str) -> tuple[str, int]:
    """``text`` with every readable LiteLLM renamed, and how many were."""
    kept = KEPT.split(text)
    names = KEPT.findall(text)
    renamed = [WORD.subn(BRAND, part) for part in kept]
    count = sum(n for _, n in renamed)
    pieces = [renamed[0][0]]
    for name, (part, _) in zip(names, renamed[1:]):
        pieces += [name, part]
    return "".join(pieces), count


def rebrand(ui_dir: Path) -> list[str]:
    """Renames LiteLLM in ``ui_dir`` and swaps its favicon; returns the problems found."""
    if not (ui_dir / "index.html").is_file():
        return [f"no compiled Admin UI at {ui_dir}"]

    total = 0
    stale = []
    for path in ui_dir.rglob("*"):
        if path.suffix not in TEXT_SUFFIXES or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        renamed, count = _rename(text)
        if count:
            path.write_text(renamed, encoding="utf-8")
            total += count
        if STALE_TITLE in renamed:
            stale.append(str(path.relative_to(ui_dir)))

    if FAVICON.is_file():
        shutil.copyfile(FAVICON, ui_dir / "favicon.ico")

    problems = [f"page title still LiteLLM's in {name}" for name in stale]
    already_done = (ui_dir / "index.html").read_text(encoding="utf-8").count(BRAND) > 0
    if total == 0 and not already_done:
        problems.append("renamed nothing: the UI bundle no longer has the text this script looks for")
    print(f"rebrand: {total} renamed in {ui_dir}")
    return problems


def main() -> int:
    ui_dir = Path(os.environ["TARS_UI_DIR"]) if os.environ.get("TARS_UI_DIR") else _ui_dir()
    problems = rebrand(ui_dir)
    for problem in problems:
        print(f"rebrand: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
