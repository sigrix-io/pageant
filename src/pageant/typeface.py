"""The faces Pageant sets its own words in, and the script that hands them to every document a lesson loads.

The overlay's captions, label and cards, the title card, the thumbnail and the terminal are set in faces the
wheel carries, not in whatever the machine recording has installed: Inter for the words (``SANS``) and JetBrains
Mono for the terminal (``MONO``), both under the SIL Open Font License 1.1 (``fonts/``, and ``NOTICE``), as
subsets of their variable files.

Each is made into a ``FontFace`` from its bytes and added to the document's font set under a family name of
Pageant's own, so an app's own copy of Inter, which may be another version, is never the one drawn, and no rule
of the app's page names it. A face made from bytes is loaded as it is made, so text set in it is laid out at its
width in the same step, and the page's CSP, which governs fonts fetched by address, has nothing to refuse. The
script is an init script: it runs as every document and frame starts, before the page's own scripts, so no
frame of a new page shows Pageant's words in a stand-in. No font is fetched while recording.
"""

from __future__ import annotations

import base64
import functools
import json
from pathlib import Path

FONTS = Path(__file__).parent / "fonts"
#: Family names the overlay and Pageant's own pages (``thumbnail.html``, ``terminal.html``) name first.
SANS = "Pageant Sans"
MONO = "Pageant Mono"
#: Each family's file, and the weights its variable file spans.
FACES = {SANS: ("Inter.woff2", "100 900"), MONO: ("JetBrainsMono.woff2", "100 800")}

_SCRIPT = """(() => {
  const faces = %s;
  for (const [family, [data, weight]] of Object.entries(faces)) {
    try {
      const raw = atob(data), bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
      document.fonts.add(new FontFace(family, bytes.buffer, { weight }));
    } catch (error) { /* a document with no font set draws in its own face */ }
  }
})();"""


@functools.cache
def script() -> str:
    """The init script that adds both families to a document's font set."""

    faces = {
        family: [base64.b64encode((FONTS / file).read_bytes()).decode("ascii"), weight]
        for family, (file, weight) in FACES.items()
    }
    return _SCRIPT % json.dumps(faces)
