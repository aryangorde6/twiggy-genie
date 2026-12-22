"""Rules the voice code must keep. How it sounds and behaves is checked in a real browser."""

import re
from pathlib import Path

import pytest

from app.agent.policy import is_weak_yes, is_yes
from app.hindi import to_latin

JS = Path(__file__).parents[1] / "app/web/js"
ALOUD, VOICE = (JS / "aloud.js").read_text(encoding="utf-8"), (JS / "voice.js").read_text(encoding="utf-8")
QUESTIONS = re.findall(r'(?:bill|again): "([^"]+)"', ALOUD)


@pytest.mark.parametrize("question", QUESTIONS)
def test_genie_can_never_say_yes_to_itself(question):
    """The microphone could catch the end of Genie's own question."""
    said = question.split()
    heard = [" ".join(said[start:end]) for start in range(len(said)) for end in range(start + 1, len(said) + 1)]
    for part in heard:
        text = to_latin(part.rstrip("?"))
        assert not is_yes(text) and not is_weak_yes(text), part


def test_every_bill_read_aloud_ends_in_one_of_those_questions():
    assert len(QUESTIONS) == 4
    assert ALOUD.count("questions.bill") == ALOUD.count("questions.again") == 1


def test_the_page_never_records_or_uploads_sound():
    assert not re.search(r"getUserMedia|MediaRecorder|AudioContext|fetch\(|XMLHttpRequest|sendBeacon", VOICE + ALOUD)
