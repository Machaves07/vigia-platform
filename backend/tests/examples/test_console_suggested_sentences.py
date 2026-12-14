"""Las frases que la consola escribe por la persona las admite el servidor (A-139, A-141).

Pasan la política del expediente con los dos validadores del lazo, y las de una acción, además, la
regla de que no recaiga sobre una persona: quien pulsa una ayuda no puede recibir un rechazo por
ella.

Las ayudas de una planta no están en el repositorio. Con ``marca-local/ayudas.ts`` en su sitio, esta
misma prueba las comprueba también.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

import pytest

from vigia_platform.ledger.free_text import FreeTextCandidate, canonical_form
from vigia_platform.loop.application.actions import person_directed
from vigia_platform.loop.validators.attribution import find_attribution
from vigia_platform.loop.validators.folding import validation_form
from vigia_platform.loop.validators.vocabulary import find_blocked, initial_vocabulary

FRONTEND: Final = Path(__file__).parents[3] / "frontend"
HELPS: Final = [FRONTEND / "src/marca/ayudas.ts", FRONTEND / "marca-local/ayudas.ts"]
_SENTENCE: Final = re.compile(r"""\bsentence:\s*(?:'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)")""")
_FOUND: Final = [
    single or double
    for file in HELPS
    if file.exists()
    for single, double in _SENTENCE.findall(file.read_text(encoding="utf-8"))
]
# Dos zonas pueden decir lo mismo con la misma frase.
SENTENCES: Final = sorted(set(_FOUND))
ACTIONS: Final = sorted(
    value
    for key, value in json.loads(
        (FRONTEND / "src/texts/scr13_steps.json").read_text(encoding="utf-8")
    ).items()
    if re.fullmatch(r"scr13_steps\.action\.\w+_suggestion", key)
)


def _accepted(text: str) -> bool:
    candidate = FreeTextCandidate(text, canonical_form(text))
    return (
        find_attribution(candidate) is None
        and find_blocked(validation_form(candidate), initial_vocabulary()) is None
    )


def test_the_sentences_are_found() -> None:
    written = sum(
        file.read_text(encoding="utf-8").count("sentence:") for file in HELPS if file.exists()
    )
    assert written >= 10
    assert len(_FOUND) == written
    assert len(ACTIONS) == 2


@pytest.mark.parametrize("sentence", SENTENCES)
def test_each_help_writes_a_sentence_the_server_accepts(sentence: str) -> None:
    assert 20 <= len(sentence) <= 1_000
    assert _accepted(sentence)


@pytest.mark.parametrize("sentence", ACTIONS)
def test_each_suggested_action_is_accepted(sentence: str) -> None:
    assert 20 <= len(sentence) <= 2_000
    assert _accepted(sentence)
    assert not person_directed(sentence)
