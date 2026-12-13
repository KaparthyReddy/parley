from parley.providers.stt_groq import parse_transcription


def seg(text, no_speech=0.01, logprob=-0.2, compression=1.2):
    return {
        "text": text,
        "no_speech_prob": no_speech,
        "avg_logprob": logprob,
        "compression_ratio": compression,
    }


def test_keeps_good_segments():
    result = parse_transcription({"segments": [seg(" Hello there."), seg(" I build APIs.")]})
    assert result.text == "Hello there. I build APIs."
    assert result.dropped_segments == 0


def test_drops_high_no_speech_segment():
    result = parse_transcription({"segments": [seg(" Thank you.", no_speech=0.9)]})
    assert result.text == ""
    assert result.dropped_segments == 1
    assert result.no_speech_prob == 0.9


def test_drops_low_logprob_segment():
    result = parse_transcription(
        {"segments": [seg(" Real words."), seg(" mumbled nonsense", logprob=-1.5)]}
    )
    assert result.text == "Real words."
    assert result.dropped_segments == 1


def test_drops_repetition_segment():
    result = parse_transcription({"segments": [seg(" you you you you", compression=3.0)]})
    assert result.text == ""
    assert result.dropped_segments == 1


def test_falls_back_to_text_without_segments():
    assert parse_transcription({"text": " plain text "}).text == "plain text"
