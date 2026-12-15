"""Typography profiles (spec: book-cleanup, typography requirement)."""

from __future__ import annotations

from conftest import make_config, synthetic

from gutenpub.blocks import EM_CLOSE, EM_OPEN
from gutenpub.cleanup import clean_book
from gutenpub.typography import NBSP, NNBSP, PROFILES

fr = PROFILES["fr"].apply
en = PROFILES["en"].apply


def test_french_punctuation_spacing():
    assert fr("«Bon, me dis-je") == f"«{NBSP}Bon, me dis-je"
    assert fr("Lidenbrock! s'écria") == f"Lidenbrock{NNBSP}! s’écria"
    assert fr("entendre raison.»") == f"entendre raison.{NBSP}»"
    assert fr("Oui, Marthe; mais") == f"Oui, Marthe{NNBSP}; mais"
    assert fr("il rentre-t-il?") == f"il rentre-t-il{NNBSP}?"
    assert fr("ces paroles retentissantes:") == f"ces paroles retentissantes{NBSP}:"


def test_french_spacing_is_idempotent_and_handles_existing_spaces():
    once = fr("« Bon ! » dit-il : oui ?")
    assert once == f"«{NBSP}Bon{NNBSP}!{NBSP}» dit-il{NBSP}: oui{NNBSP}?"
    assert fr(once) == once


def test_french_leaves_urls_times_and_double_marks():
    assert fr("à 2:30 voir http://gallica.bnf.fr") == "à 2:30 voir http://gallica.bnf.fr"
    assert fr("Quoi!?") == f"Quoi{NNBSP}!?"


def test_french_dialogue_dash():
    assert fr("—Oui, Marthe") == f"—{NBSP}Oui, Marthe"


def test_french_spacing_around_emphasis():
    assert fr(f"{EM_OPEN}Axel{EM_CLOSE}!") == f"{EM_OPEN}Axel{EM_CLOSE}{NNBSP}!"


def test_english_quotes():
    assert en('"Come," cried Tars Tarkas, "we must go."') == "“Come,” cried Tars Tarkas, “we must go.”"
    assert en("It's the pirate's 'gun'") == "It’s the pirate’s ‘gun’"
    assert en("wait--now") == "wait—now"


def test_english_keeps_existing_curly_quotes():
    text = "“Die, cursed thern,” was half choked in the pirate’s windpipe"
    assert en(text) == text


def test_quotes_around_emphasis():
    assert en(f'"{EM_OPEN}word{EM_CLOSE}"') == f"“{EM_OPEN}word{EM_CLOSE}”"


def test_profile_from_language_applied_after_check():
    source = synthetic("\n«Bon, me dis-je!»\n")
    content = clean_book(make_config(source, "fr"), source)
    assert content.issues == []
    assert content.works[0].blocks[0].text == f"«{NBSP}Bon, me dis-je{NNBSP}!{NBSP}»"


def test_every_profile_lists_its_character_changes():
    for profile in PROFILES.values():
        assert profile.character_changes


def test_interrupted_speech_closes_the_quote():
    from gutenpub.typography import curl_quotes

    assert curl_quotes('I could tell them of lamps--"'.replace("--", "—")) == "I could tell them of lamps—”"
    assert curl_quotes('"Wait--" he said.'.replace("--", "—")) == "“Wait—” he said."
    assert curl_quotes('He said—"Stop!"') == "He said—“Stop!”"
