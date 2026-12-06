"""Search that ignores accents, case and whether a name was typed in Greek or Latin letters.

Both the stored names and the search text are reduced to the same plain Latin form, so
"Ακρόπολη", "akropoli" and "AKROPOLI" all meet in the middle. Greeklish spelling varies (η as i
or h, υ as y or i, χ as ch or h), so the reduced form also merges the common variants.
"""

import re
import unicodedata

# Two-letter Greek combinations first, so they win over their single letters.
GREEK_PAIRS = {
    "ου": "ou",
    "αι": "ai",
    "ει": "ei",
    "οι": "oi",
    "μπ": "b",
    "ντ": "d",
    "γκ": "g",
    "γγ": "ng",
}
GREEK_LETTERS = {
    "α": "a",
    "β": "v",
    "γ": "g",
    "δ": "d",
    "ε": "e",
    "ζ": "z",
    "η": "i",
    "θ": "th",
    "ι": "i",
    "κ": "k",
    "λ": "l",
    "μ": "m",
    "ν": "n",
    "ξ": "x",
    "ο": "o",
    "π": "p",
    "ρ": "r",
    "σ": "s",
    "ς": "s",
    "τ": "t",
    "υ": "y",
    "φ": "f",
    "χ": "ch",
    "ψ": "ps",
    "ω": "o",
}
# Latin spellings that mean the same sound, reduced to one form. Order matters.
LATIN_VARIANTS = (
    ("ch", "h"),
    ("ph", "f"),
    ("ks", "x"),
    ("ou", "u"),
    ("y", "i"),
    ("w", "o"),
    ("ee", "i"),
    ("mp", "b"),
    ("nt", "d"),
)
PAIR_PATTERN = re.compile("|".join(GREEK_PAIRS))


def strip_accents(text):
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def search_key(*texts):
    """One searchable string for any number of names, in reduced Latin form."""
    keys = []
    for text in texts:
        if not text:
            continue
        plain = strip_accents(text).lower()
        plain = PAIR_PATTERN.sub(lambda match: GREEK_PAIRS[match.group()], plain)
        plain = "".join(GREEK_LETTERS.get(char, char) for char in plain)
        for spelling, reduced in LATIN_VARIANTS:
            plain = plain.replace(spelling, reduced)
        plain = re.sub(r"[^a-z0-9]+", " ", plain).strip()
        if plain:
            keys.append(plain)
    return " | ".join(keys)
