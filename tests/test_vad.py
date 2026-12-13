import numpy as np

from parley.audio.vad import FRAME_BYTES, EnergyVAD, FrameVAD, Framer


def tone(amplitude: int) -> bytes:
    samples = np.sin(np.linspace(0, 200, FRAME_BYTES // 2)) * amplitude
    return samples.astype(np.int16).tobytes()


def test_silence_is_not_speech():
    vad = EnergyVAD()
    assert vad.is_speech(b"\x00" * FRAME_BYTES) is False


def test_low_noise_is_not_speech():
    vad = EnergyVAD()
    assert vad.is_speech(tone(60)) is False


def test_loud_tone_is_speech():
    vad = EnergyVAD()
    assert vad.is_speech(tone(8000)) is True


def test_frame_vad_falls_back_to_energy():
    vad = FrameVAD(backend="energy")
    assert vad.backend == "energy"
    assert vad.is_speech(tone(8000)) is True
    assert vad.is_speech(b"\x00" * FRAME_BYTES) is False


def test_framer_splits_into_fixed_frames():
    framer = Framer()
    frames = framer.push(b"\x00" * (FRAME_BYTES * 2 + 10))
    assert len(frames) == 2
    assert all(len(f) == FRAME_BYTES for f in frames)
    assert len(framer.push(b"\x00" * (FRAME_BYTES - 10))) == 1
