"""Compile .po files to .mo using polib, so translators don't need GNU gettext on Windows."""

from pathlib import Path

import polib

LOCALE_DIR = Path(__file__).resolve().parent.parent / "locale"

for po_path in LOCALE_DIR.glob("*/LC_MESSAGES/django.po"):
    polib.pofile(str(po_path)).save_as_mofile(str(po_path.with_suffix(".mo")))
    print(f"Compiled {po_path.relative_to(LOCALE_DIR)}")
