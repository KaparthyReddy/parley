import numpy as np

from parley.audio.quality import judge_utterance, loud_rms
from parley.audio.vad import FRAME_BYTES

LOUD = 3000.0


def tone(amplitude: int, frames: int = 10) -> bytes:
    samples = np.sin(np.linspace(0, 400, 480 * frames)) * amplitude
    return samples.astype(np.int16).tobytes()


def test_rms_silence_is_zero():
    assert loud_rms(b"\x00" * FRAME_BYTES * 5) == 0.0


def test_rms_loud_tone():
    assert loud_rms(tone(8000)) > 4000


def test_rms_ignores_silent_tail():
    pcm = tone(8000, 10) + b"\x00" * FRAME_BYTES * 3
    assert loud_rms(pcm) > 4000


def test_quiet_audio_rejected():
    text, reason = judge_utterance("hello there", 1000, 50.0)
    assert text == ""
    assert reason == "too quiet"


def test_short_thank_you_is_hallucination():
    text, reason = judge_utterance("Thank you.", 800, LOUD)
    assert text == ""
    assert reason == "known hallucination"


def test_long_turn_with_thanks_is_kept():
    spoken = "I led the payments migration and then thank you"
    text, reason = judge_utterance(spoken, 6000, LOUD)
    assert reason is None
    assert text == spoken


def test_trailing_thank_you_is_stripped_on_short_turn():
    text, reason = judge_utterance("and and the back is so Thank you.", 2000, LOUD)
    assert reason is None
    assert text == "and and the back is so"


def test_filler_only_rejected():
    assert judge_utterance("Um, hmm.", 1200, LOUD) == ("", "filler only")


def test_repetitive_text_rejected():
    assert judge_utterance("you you you you you", 2000, LOUD) == ("", "repetitive")


def test_known_pattern_rejected():
    text, reason = judge_utterance("Thanks for watching!", 2000, LOUD)
    assert text == ""
    assert reason == "known hallucination"


def test_normal_answer_passes_unchanged():
    spoken = "I built a payments service in Python"
    assert judge_utterance(spoken, 3000, LOUD) == (spoken, None)
