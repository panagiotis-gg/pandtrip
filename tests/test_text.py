import pytest

from apps.core.text import search_key


@pytest.mark.parametrize(
    ("stored", "typed"),
    [
        ("Ακρόπολη", "akropoli"),
        ("Ακρόπολη", "ΑΚΡΟΠΟΛΗ"),
        ("Ακρόπολη", "ακροπολη"),
        ("Μοναστηράκι", "monastiraki"),
        ("Χανιά", "chania"),
        ("Χανιά", "hania"),
        ("Ψυρρή", "psyrri"),
        ("Μπουγάτσα", "bougatsa"),
        ("Café Lisboa", "cafe"),
        ("Pastéis de Belém", "belem"),
        ("Θεσσαλονίκη", "Thessaloniki"),
    ],
)
def test_names_match_whatever_the_alphabet_accents_or_case(stored, typed):
    assert search_key(typed) in search_key(stored)


def test_several_names_are_kept_apart_so_words_do_not_run_together():
    key = search_key("Λευκός Πύργος", "White Tower")

    assert key.count(" | ") == 1
    assert search_key("pyrgos") in key
    assert search_key("tower") in key


def test_empty_names_are_skipped():
    assert search_key("", None, "Plaka") == "plaka"
