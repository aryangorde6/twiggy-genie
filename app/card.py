"""The page behind the cards that an assistant's app shows for dishes, a bill or an order.

The app puts it in a closed frame that may not load anything, so everything is written into one file: the
drawing code the website uses too, and the card's own script and style.
"""

import re
from functools import cache
from pathlib import Path

ADDRESS = "ui://twiggy/card.html"
WEB = Path(__file__).parent / "web"
# In this order, because each one uses what stands before it.
SCRIPTS = ("js/dom.js", "js/plates.js", "js/draw.js", "card/card.js")

_IMPORT = re.compile(r'^import (\{[^}]*\}) from "[^"]*?([\w-]+)\.js";$', re.M)
_EXPORT = re.compile(r"^export (const|function|async function) (\w+)", re.M)
_COMMENT = re.compile(r"^\s*//.*\n", re.M)


def _inlined(path: str) -> str:
    """One module as a block of its own, so that two files may use the same name for different things."""
    source = _COMMENT.sub("", (WEB / path).read_text(encoding="utf-8"))
    offered = ", ".join(name for _, name in _EXPORT.findall(source))
    source = _EXPORT.sub(r"\1 \2", _IMPORT.sub(r"const \1 = modules.\2;", source))
    return f"{{\n{source}modules.{Path(path).stem} = {{ {offered} }};\n}}\n"


@cache
def html() -> str:
    style = (WEB / "card/card.css").read_text(encoding="utf-8")
    script = "const modules = {};\n" + "".join(map(_inlined, SCRIPTS))
    return (
        '<!doctype html>\n<html lang="en-IN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Twiggy</title>\n'
        f"<style>\n{style}</style>\n</head>\n<body>\n"
        '<main id="card" aria-live="polite"><p>Asking Twiggy…</p></main>\n'
        f'<script type="module">\n{script}</script>\n</body>\n</html>\n'
    )
