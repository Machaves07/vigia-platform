"""Las frases que la consola sugiere al clasificar desde el día (A-139) las admite el servidor.

Pasan la política del expediente con los dos validadores del lazo, solas y una detrás de otra: quien
pulsa una sugerencia no puede recibir un rechazo por ella.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

import pytest

from vigia_platform.ledger.free_text import FreeTextCandidate, canonical_form
from vigia_platform.loop.validators.attribution import find_attribution
from vigia_platform.loop.validators.folding import validation_form
from vigia_platform.loop.validators.vocabulary import find_blocked, initial_vocabulary

TEXTS: Final = Path(__file__).parents[3] / "frontend/src/texts/scr13_review.json"
SENTENCES: Final[dict[str, str]] = {
    key: value
    for key, value in json.loads(TEXTS.read_text(encoding="utf-8")).items()
    if re.match(r"scr13_review\.suggestion\.", key)
}


def _accepted(text: str) -> bool:
    candidate = FreeTextCandidate(text, canonical_form(text))
    return (
        find_attribution(candidate) is None
        and find_blocked(validation_form(candidate), initial_vocabulary()) is None
    )


@pytest.mark.parametrize("key", sorted(SENTENCES))
def test_each_suggested_sentence_is_accepted(key: str) -> None:
    assert 20 <= len(SENTENCES[key]) <= 1_000
    assert _accepted(SENTENCES[key])


def test_the_sentences_of_an_answer_are_accepted_together() -> None:
    assert len(SENTENCES) >= 3
    for outcome in ("confirmed", "false_positive", "authorized_operation"):
        own = [value for key, value in sorted(SENTENCES.items()) if f".{outcome}_" in key]
        assert own
        assert _accepted(" ".join(own))
