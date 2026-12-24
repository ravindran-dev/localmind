"""Pure-logic tests for the voice helpers: no microphone, models or audio devices."""

import asyncio
import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.jarvis_voice import (
    SPEECH_CHAR_BUDGET,
    WAKE_WORD,
    SilenceGate,
    SpeechBuffer,
    speech_text,
)


def pcm(level: int, samples: int = 1600) -> bytes:
    return struct.pack(f"<{samples}h", *([level] * samples))


def spoken(buffer: SpeechBuffer, *pieces: str, final: bool = True) -> list[str]:
    chunks: list[str] = []
    for index, piece in enumerate(pieces):
        chunks += buffer.feed(piece, final=final and index == len(pieces) - 1)
    return chunks


# ---- wake word

@pytest.mark.parametrize("heard", [
    "Jarvis open the browser",
    "jarvis, open the browser",
    "Hey Jarvis open the browser",
    "hi jarvis. open the browser",
    "OK Jarvis: open the browser",
    "  Jervis open the browser",
    "Jar vice open the browser",
    "Hey Ultron, open the browser",
])
def test_wake_word_is_stripped_from_the_command(heard):
    match = WAKE_WORD.match(heard)
    assert match
    assert heard[match.end():].strip() == "open the browser"


def test_wake_word_alone_leaves_no_command():
    match = WAKE_WORD.match("Hey Jarvis.")
    assert match
    assert "Hey Jarvis."[match.end():].strip() == ""


@pytest.mark.parametrize("heard", [
    "open the browser",
    "tell Jarvis I said hi",
    "jarvisx open it",
    "",
])
def test_wake_word_must_start_the_sentence_as_a_whole_word(heard):
    assert WAKE_WORD.match(heard) is None


def test_desktop_listening_leaves_whisper_unloaded_until_speech(monkeypatch):
    from scripts import jarvis_voice

    vad = pytest.importorskip("faster_whisper.vad")
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(jarvis_voice, "load_whisper", lambda **_: pytest.fail("Loaded Whisper on silence"))
    monkeypatch.setattr(jarvis_voice.importlib.util, "find_spec", lambda _: None)
    monkeypatch.setenv("LOCALMIND_MIC_TARGET", "test.mic")

    async def probe():
        finished = asyncio.Event()
        frames = 0

        async def readexactly(size):
            nonlocal frames
            frames += 1
            if frames == 4:
                finished.set()
            return bytes(size)

        async def drain():
            return b""

        async def record(*args, **_kwargs):
            assert "--target=test.mic" in args
            stdout = SimpleNamespace(readexactly=readexactly, read=drain)
            return SimpleNamespace(stdout=stdout, returncode=0, wait=drain)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", record)
        events = []
        await jarvis_voice.listen_desktop(True, lambda name, **_: events.append(name), finished)
        assert events == ["armed", "empty"]

    asyncio.run(probe())


def test_wake_detector_does_not_wait_for_a_pending_transcript(monkeypatch):
    from scripts import jarvis_voice

    vad = pytest.importorskip("faster_whisper.vad")

    async def probe():
        finished = asyncio.Event()
        fallback_started = asyncio.Event()
        frames = 0

        async def readexactly(size):
            nonlocal frames
            await asyncio.sleep(0)
            frames += 1
            return bytes(size)

        async def drain():
            return b""

        async def record(*args, **kwargs):
            stdout = SimpleNamespace(readexactly=readexactly, read=drain)
            return SimpleNamespace(stdout=stdout, returncode=0, wait=drain)

        async def to_thread(func, *args, **kwargs):
            if func is jarvis_voice.transcribe_pcm:
                fallback_started.set()
                await asyncio.Event().wait()
            return object()

        def emit(event, **fields):
            events.append(event)
            if event == "wake_detected":
                assert fallback_started.is_set()
                finished.set()

        detector = SimpleNamespace(
            process_raw=lambda _: None,
            hyp=lambda: frames == 25,
            seg=lambda: [SimpleNamespace(word="jarvis ", end_frame=119)],
        )
        monkeypatch.setattr(jarvis_voice, "wake_detector", lambda: detector)
        monkeypatch.setattr(vad, "get_speech_timestamps",
                            lambda *_args, **_kwargs: [{"end": 2800}] if frames == 4 else [])
        monkeypatch.setattr(asyncio, "create_subprocess_exec", record)
        monkeypatch.setattr(asyncio, "to_thread", to_thread)
        events = []
        await asyncio.wait_for(jarvis_voice.listen_desktop(True, emit, finished), 2)
        assert events == ["armed", "wake_detected", "empty"]

    asyncio.run(probe())


def test_desktop_speech_prepares_the_next_sentence_during_playback(monkeypatch):
    from scripts import jarvis_voice

    async def probe():
        second_ready = asyncio.Event()
        prepared = {}
        played = []

        def write(line):
            request = json.loads(line)
            audio = Path(request["path"])
            audio.touch()
            prepared[audio] = request["text"]

        async def drain():
            return None

        async def readline():
            if len(prepared) == 2:
                second_ready.set()
            return b"ready\n"

        async def run_worker(*args, **kwargs):
            return SimpleNamespace(
                stdin=SimpleNamespace(write=write, drain=drain),
                stdout=SimpleNamespace(readline=readline), returncode=0, wait=drain,
            )

        async def play(program, path, *, timeout):
            assert program == "pw-play"
            played.append(prepared[Path(path)])
            if len(played) == 1:
                await asyncio.wait_for(second_ready.wait(), timeout=1)

        async def sentences():
            yield "First sentence."
            yield "Second sentence."

        monkeypatch.setattr(asyncio, "create_subprocess_exec", run_worker)
        monkeypatch.setattr(jarvis_voice, "_run", play)
        await jarvis_voice.speak_stream(sentences(), preload=True)
        assert played == ["First sentence.", "Second sentence."]
        assert all(not path.exists() for path in prepared)

    asyncio.run(probe())


def test_voice_stop_cancels_playback(monkeypatch):
    from scripts import jarvis_voice

    async def probe():
        playing = asyncio.Event()
        cancelled = asyncio.Event()

        async def drain():
            return None

        async def readline():
            return b"ready\n"

        async def worker(*args, **kwargs):
            return SimpleNamespace(
                stdin=SimpleNamespace(write=lambda _: None, drain=drain),
                stdout=SimpleNamespace(readline=readline), wait=drain, returncode=0,
            )

        async def play(*args, **kwargs):
            playing.set()
            try:
                await asyncio.sleep(30)
            finally:
                cancelled.set()

        async def stop(source, echo):
            assert source == "echo-free"
            assert not echo()
            await playing.wait()
            return True

        async def routes():
            return "echo-free", "speaker"

        async def sentences():
            yield "This is still playing."

        monkeypatch.setattr(asyncio, "create_subprocess_exec", worker)
        monkeypatch.setattr(jarvis_voice, "_run", play)
        monkeypatch.setattr(jarvis_voice, "listen_for_stop", stop)
        monkeypatch.setattr(jarvis_voice, "speech_routes", routes)
        assert await asyncio.wait_for(jarvis_voice.speak_stream(sentences(), voice_stop=True), 2)
        assert cancelled.is_set()

    asyncio.run(probe())


# ---- what gets read aloud

def test_speech_text_drops_markdown_but_keeps_the_words():
    text = "## Title\n- **bold** and `code`\n[a link](https://example.com) see https://example.com/x"
    assert speech_text(text) == "Title bold and code a link see"


def test_speech_text_skips_code_blocks():
    assert speech_text("Before\n```python\nprint('x')\n```\nAfter") == "Before After"
    assert speech_text("Before\n```\nunterminated") == "Before"


def test_speech_text_is_capped_at_a_word_boundary():
    text = speech_text("word " * 2000)
    assert len(text) <= SPEECH_CHAR_BUDGET
    assert not text.endswith(" ")
    assert set(text.split()) == {"word"}


def test_speech_text_reads_a_full_default_reply():
    # About 1024 tokens of plain prose, the default JARVIS reply ceiling.
    reply = "This sentence is about fifty characters long. " * 80
    assert len(reply.strip()) > 1800
    assert speech_text(reply) == reply.strip()


def test_speech_text_takes_a_custom_limit():
    text = speech_text("alpha beta gamma delta", limit=12)
    assert text == "alpha beta"


# ---- speech buffer: sentences from a streaming reply

def test_buffer_waits_for_a_whole_sentence():
    buffer = SpeechBuffer()
    assert buffer.feed("Opening the") == []
    assert buffer.feed(" browser now. Then") == ["Opening the browser now."]
    assert buffer.feed(" it is done.", final=True) == ["Then it is done."]


def test_buffer_flushes_unfinished_text_at_the_end():
    assert spoken(SpeechBuffer(), "No full stop here") == ["No full stop here"]


def test_buffer_never_speaks_fenced_code():
    chunks = spoken(SpeechBuffer(), "Run this.\n```sh\nrm -rf /\n```\nThat is all.")
    assert chunks == ["Run this.", "That is all."]
    assert not any("rm" in chunk for chunk in chunks)


def test_buffer_handles_a_fence_split_across_chunks():
    chunks = spoken(SpeechBuffer(), "Intro.\n``", "`py\nsecret()\n``", "`\nOutro.")
    assert chunks == ["Intro.", "Outro."]


def test_buffer_stops_after_its_character_budget():
    buffer = SpeechBuffer()
    total = []
    for _ in range(80):
        total += buffer.feed("This sentence is about fifty characters long. " * 2)
    assert sum(len(chunk) for chunk in total) <= SPEECH_CHAR_BUDGET
    assert buffer.feed("More text. ", final=True) == []


def test_buffer_speaks_a_long_reply_past_the_old_1800_character_cut():
    sentences = spoken(SpeechBuffer(), "This sentence is about fifty characters long. " * 80)
    assert len(sentences) == 80
    assert sum(len(chunk) for chunk in sentences) > 1800


def test_buffer_respects_a_custom_budget_at_a_word_boundary():
    buffer = SpeechBuffer(budget=20)
    chunks = spoken(buffer, "One two three four five six seven.")
    assert chunks == ["One two three four"]
    assert buffer.remaining == 0
    assert buffer.feed("More text.", final=True) == []


def test_buffer_never_speaks_a_word_fragment_when_the_budget_runs_out():
    buffer = SpeechBuffer(budget=3)
    assert spoken(buffer, "Supercalifragilistic is long.") == []


def test_first_chunk_starts_early_on_a_long_unfinished_sentence():
    early = SpeechBuffer(first_chunk_chars=30)
    chunks = early.feed("This opening sentence keeps going without any full stop at all")
    assert chunks
    assert len(chunks[0]) <= 30
    assert early.first_chunk_chars == 0  # only the first chunk is cut short

    patient = SpeechBuffer()
    assert patient.feed("This opening sentence keeps going without any full stop at all") == []


# ---- silence gate

def test_gate_ignores_silence_before_speech():
    gate = SilenceGate()
    assert not any(gate.feed(pcm(0)) for _ in range(50))
    assert not gate.heard_speech


def test_gate_stops_after_a_pause_that_follows_speech():
    gate = SilenceGate()
    assert not gate.feed(pcm(3000))
    assert not gate.feed(pcm(3000))
    assert gate.heard_speech
    results = [gate.feed(pcm(0)) for _ in range(10)]
    assert results[:-1] == [False] * 9
    assert results[-1] is True


def test_gate_needs_two_loud_frames_in_a_row_to_count_as_speech():
    gate = SilenceGate()
    gate.feed(pcm(3000))   # a click
    gate.feed(pcm(0))
    gate.feed(pcm(3000))
    assert not gate.heard_speech


def test_gate_resets_the_pause_when_speech_resumes():
    gate = SilenceGate()
    gate.feed(pcm(3000))
    gate.feed(pcm(3000))
    for _ in range(9):
        assert not gate.feed(pcm(0))
    gate.feed(pcm(3000))
    assert not gate.feed(pcm(0))
    assert gate.quiet_frames == 1


def test_gate_treats_empty_audio_as_quiet():
    gate = SilenceGate()
    assert gate.feed(b"") is False
    assert gate.quiet_frames == 1
