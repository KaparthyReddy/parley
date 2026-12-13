from parley.audio.turn_detector import TurnDetector, TurnEventType
from parley.audio.vad import FRAME_BYTES

SPEECH = b"\x01" * FRAME_BYTES
SILENCE = b"\x00" * FRAME_BYTES


class FakeVAD:
    def is_speech(self, frame: bytes) -> bool:
        return frame[0] == 1


def types(events):
    return [e.type for e in events]


def test_speech_then_silence_ends_turn():
    detector = TurnDetector(FakeVAD())
    events = detector.feed(SPEECH * 20 + SILENCE * 30)
    assert types(events) == [TurnEventType.SPEECH_START, TurnEventType.SPEECH_END]
    assert events[1].speech_ms == 600
    assert len(events[1].pcm) % FRAME_BYTES == 0


def test_short_blip_is_discarded():
    detector = TurnDetector(FakeVAD())
    events = detector.feed(SPEECH * 6 + SILENCE * 30)
    assert types(events) == [TurnEventType.SPEECH_START, TurnEventType.DISCARDED]


def test_too_short_never_starts():
    detector = TurnDetector(FakeVAD())
    assert detector.feed(SPEECH * 3 + SILENCE * 40) == []


def test_patience_grows_after_long_speech():
    detector = TurnDetector(FakeVAD())
    first = detector.feed(SPEECH * 250 + SILENCE * 30)
    assert types(first) == [TurnEventType.SPEECH_START]
    second = detector.feed(SILENCE * 10)
    assert types(second) == [TurnEventType.SPEECH_END]


def test_preroll_included_and_tail_trimmed():
    detector = TurnDetector(FakeVAD())
    events = detector.feed(SILENCE * 20 + SPEECH * 20 + SILENCE * 30)
    end = events[-1]
    assert end.type is TurnEventType.SPEECH_END
    assert len(end.pcm) == 30 * FRAME_BYTES


def test_arbitrary_chunk_sizes():
    stream = SPEECH * 20 + SILENCE * 30
    detector = TurnDetector(FakeVAD())
    events = []
    for i in range(0, len(stream), 1000):
        events.extend(detector.feed(stream[i : i + 1000]))
    assert types(events) == [TurnEventType.SPEECH_START, TurnEventType.SPEECH_END]


def test_detector_reusable_after_turn():
    detector = TurnDetector(FakeVAD())
    detector.feed(SPEECH * 20 + SILENCE * 30)
    events = detector.feed(SPEECH * 20 + SILENCE * 30)
    assert types(events) == [TurnEventType.SPEECH_START, TurnEventType.SPEECH_END]
