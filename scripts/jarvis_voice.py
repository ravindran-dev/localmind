"""On-device microphone transcription and reply playback for the terminal."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
import wave
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "localmind/voice"
WHISPER = DATA / "whisper-base"
WHISPER_SMALL = DATA / "whisper-small"
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
PIPER_PATH = "en/en_US/lessac/medium/en_US-lessac-medium.onnx"
PIPER = DATA / "piper" / PIPER_PATH
RYAN_PATH = "en/en_US/ryan/medium/en_US-ryan-medium.onnx"
RYAN = DATA / "piper" / RYAN_PATH
MAX_RECORD_SECONDS = 30
SAMPLE_RATE = 16000
FRAME_SAMPLES = 1600
DESKTOP_FRAME_SAMPLES = 800
DESKTOP_START_SECONDS = 8
DESKTOP_FOLLOW_UP_SECONDS = 6
DESKTOP_UTTERANCE_SECONDS = 15
DESKTOP_PAUSE_SAMPLES = int(SAMPLE_RATE * 0.65)
LEVEL_RATE = 25
VOICE_NAMES = "Jarvis, Dmon, Ultron, LocalMind"
VOICE_STYLES = ("natural", "jarvis", "ultron")
SENTENCE_END = re.compile(r"[.!?…](?:[\"'”’)]*)(?=\s)")
WAKE_WORD = re.compile(
    r"^\W*(?:(?:hey|hi|okay|ok)[ ,]+)?(?:jarvis|jervis|jar vice|ultron)\b[\s,.!?:;–—-]*",
    re.IGNORECASE,
)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# Characters of one reply that are read aloud. Long enough for a full default
# reply (about 1024 tokens); the rest stays on screen.
SPEECH_CHAR_BUDGET = 4800


def readiness() -> dict[str, bool]:
    return {
        "microphone": bool(shutil.which("pw-record")),
        "transcription": bool(importlib.util.find_spec("faster_whisper"))
        and all((WHISPER / name).is_file() for name in WHISPER_FILES),
        "playback": bool(shutil.which("pw-play")),
        "speech": bool(importlib.util.find_spec("piper"))
        and PIPER.is_file() and PIPER.with_suffix(".onnx.json").is_file(),
    }


def setup_models(*, accurate: bool = False) -> None:
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import snapshot_download

    DATA.mkdir(parents=True, mode=0o700, exist_ok=True)
    if accurate:
        snapshot_download(
            "Systran/faster-whisper-small", revision="536b0662742c02347bc0e980a01041f333bce120",
            local_dir=WHISPER_SMALL, allow_patterns=list(WHISPER_FILES), token=False,
        )
        return
    snapshot_download(
        "Systran/faster-whisper-base", revision="ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
        local_dir=WHISPER, allow_patterns=list(WHISPER_FILES), token=False,
    )
    voice_files = [file for voice in (PIPER_PATH, RYAN_PATH)
                   for file in (voice, voice + ".json", str(Path(voice).parent / "MODEL_CARD"))]
    snapshot_download(
        "rhasspy/piper-voices", revision="7d1912925c997866f80a3948d2122926c87a6058",
        local_dir=DATA / "piper", allow_patterns=voice_files, token=False,
    )


def desktop_voice_model() -> Path:
    return RYAN if RYAN.is_file() and RYAN.with_suffix(".onnx.json").is_file() else PIPER


def speech_text(markdown: str, limit: int = SPEECH_CHAR_BUDGET) -> str:
    text = re.sub(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}\1[ \t]*$|\Z)", "", markdown)
    text = re.sub(r"!?\[([^\]]+)\]\([^\n)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"(?m)^\s*(?:[#>]+|[-*+])\s+", "", text)
    text = " ".join(text.replace("`", "").replace("**", "").split())
    if len(text) > limit:
        return text[:limit].rsplit(" ", 1)[0]
    return text


class SilenceGate:
    """Stop after about a second of quiet following speech."""

    def __init__(self) -> None:
        self.loud_frames = 0
        self.quiet_frames = 0
        self.heard_speech = False

    def feed(self, pcm: bytes) -> bool:
        samples = memoryview(pcm).cast("h")
        level = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) if samples else 0
        if level >= 240:
            self.loud_frames += 1
            self.heard_speech = self.heard_speech or self.loud_frames >= 2
            self.quiet_frames = 0
        else:
            self.loud_frames = 0
            self.quiet_frames += 1
        return self.heard_speech and self.quiet_frames >= 10


class SpeechBuffer:
    """Extract speakable sentences while the model streams Markdown."""

    def __init__(self, *, first_chunk_chars: int = 0, budget: int = SPEECH_CHAR_BUDGET) -> None:
        self.pending = ""
        self.fence = ""
        self.remaining = budget
        self.first_chunk_chars = first_chunk_chars

    def feed(self, text: str, *, final: bool = False) -> list[str]:
        if not self.remaining:
            return []
        self.pending += text
        chunks = []
        while self.pending and self.remaining:
            line, newline, rest = self.pending.partition("\n")
            marker = FENCE.match(line)
            if self.fence or marker:
                if not newline and not final:
                    break
                if self.fence:
                    if marker and marker[1].startswith(self.fence) and not line[marker.end():].strip():
                        self.fence = ""
                else:
                    self.fence = marker[1]
                self.pending = rest
                continue
            if not newline and not final and line.lstrip().startswith(("`", "~")) and len(line.strip()) < 3:
                break
            ending = SENTENCE_END.search(line + (" " if newline else ""))
            if ending:
                segment = line[:ending.end()]
                tail = line[ending.end():]
                self.pending = tail + newline + rest if tail.strip() else rest if newline else tail
            elif newline or final:
                segment = line
                self.pending = rest
            elif self.first_chunk_chars and len(line) >= self.first_chunk_chars:
                boundary = line.rfind(" ", 0, self.first_chunk_chars + 1)
                if boundary < self.first_chunk_chars // 2:
                    break
                segment, self.pending = line[:boundary], line[boundary + 1:]
            else:
                break
            plain = speech_text(segment)
            if len(plain) > self.remaining:
                # Out of budget: end on a whole word and stop reading aloud.
                cut = plain[:self.remaining + 1]
                plain = cut.rsplit(" ", 1)[0].rstrip() if " " in cut else ""
                self.remaining = 0
            if plain:
                chunks.append(plain)
                self.remaining = max(0, self.remaining - len(plain))
                self.first_chunk_chars = 0
        return chunks


def load_whisper(*, desktop: bool = False, wake_only: bool = False):
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper import WhisperModel

    options = {"device": "cpu", "compute_type": "int8", "local_files_only": True}
    if wake_only:
        options["cpu_threads"] = 2
    if desktop and all((WHISPER_SMALL / name).is_file() for name in WHISPER_FILES):
        try:
            return WhisperModel(str(WHISPER_SMALL), **options)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"Whisper Small could not load. Using Whisper Base. {error}", file=sys.stderr)
    return WhisperModel(str(WHISPER), **options)


def pcm_samples(pcm: bytes, *, normalize: bool = False):
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if normalize and samples.size:
        peak = np.abs(samples).max()
        if 0 < peak < 0.45:
            samples *= min(24, 0.45 / peak)
    return samples


def transcribe_short(model, samples) -> str | None:
    """Transcribe one phrase using only the audio there is, or None if unsure.

    Whisper normally pads every clip to 30 seconds, which took over 4 seconds
    per phrase on a laptop in power-saver mode. This took about half a second.
    """
    language = os.environ.get("LOCALMIND_VOICE_LANGUAGE", "en")
    seconds = len(samples) / SAMPLE_RATE
    if language == "auto" or seconds > 25 or not hasattr(model, "feature_extractor"):
        return None
    import numpy as np
    from faster_whisper.tokenizer import Tokenizer

    # Shorter windows than this start to repeat or mishear words.
    frames = int(max(8, seconds + 1.5) * 100) // 2 * 2
    features = model.feature_extractor(samples)[:, :frames]
    features = np.pad(features, ((0, 0), (0, frames - features.shape[1])))
    tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language=language)
    prompt = model.get_prompt(tokenizer, [], without_timestamps=True, hotwords=VOICE_NAMES)
    result = model.model.generate(
        model.encode(features), [prompt], beam_size=1, max_length=min(440, len(prompt) + int(seconds * 7) + 8),
        return_scores=True, suppress_blank=True,
    )[0]
    if result.scores[0] >= -0.9:
        return tokenizer.decode(result.sequences_ids[0]).strip()
    # A hum or a knock scores far below real words. Longer sound deserves a full pass.
    return "" if seconds < 2.5 else None


def transcribe_pcm(
    model, pcm: bytes, *, normalize: bool = False, wake: bool = False,
    desktop: bool = False, wake_only: bool = False,
) -> str:
    samples = pcm_samples(pcm, normalize=normalize)
    if desktop and (text := transcribe_short(model, samples)) is not None:
        return text
    options = {"vad_parameters": {"threshold": 0.35}} if normalize else {}
    if desktop or wake:
        options["hotwords"] = VOICE_NAMES
    if wake_only:
        options.update(temperature=0.0, max_new_tokens=32)
    segments, _info = model.transcribe(
        samples, beam_size=3 if desktop and not wake_only else 1,
        vad_filter=True, condition_on_previous_text=False, without_timestamps=True, **options,
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def transcribe_file(audio: Path) -> str:
    with wave.open(str(audio), "rb") as recording:
        if (recording.getframerate(), recording.getnchannels(), recording.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Dictation requires 16 kHz mono PCM audio.")
        frames = recording.readframes((MAX_RECORD_SECONDS + 1) * SAMPLE_RATE)
    return transcribe_pcm(load_whisper(), frames)


def wake_detector():
    if not importlib.util.find_spec("pocketsphinx"):
        return None
    from pocketsphinx import Decoder

    decoder = Decoder(lm=None, kws_delay=2, loglevel="ERROR")
    for word, phones in (("ultron", "AH L T R AA N"), ("ultron(2)", "AH L T R AH N")):
        if not decoder.lookup_word(word):
            decoder.add_word(word, phones)
    with tempfile.NamedTemporaryFile(mode="w") as keywords:
        keywords.write("jarvis /1e-12/\nultron /1e-18/\n")
        keywords.flush()
        decoder.add_kws("dmon", keywords.name)
    decoder.activate_search("dmon")
    decoder.start_utt()
    return decoder


async def listen_desktop(
    wake: bool, emit: Callable[..., None], finish: asyncio.Event, *, follow_up: bool = False,
) -> None:
    """Keep one capture stream open and transcribe speech segments locally."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    detector = wake_detector() if wake or follow_up else None
    target = os.environ.get("LOCALMIND_MIC_TARGET")
    process = await asyncio.create_subprocess_exec(
        "pw-record", "--raw", f"--rate={SAMPLE_RATE}", "--channels=1", "--format=s16", "--latency=20ms",
        *([f"--target={target}"] if target else []), "-",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    model = None
    wake_model = None
    pending_wake = None
    loop = asyncio.get_running_loop()
    frame_size = DESKTOP_FRAME_SAMPLES * 2
    waiting = wake
    wake_end = None
    detector_offset = 0
    start_seconds = DESKTOP_FOLLOW_UP_SECONDS if follow_up else DESKTOP_START_SECONDS
    deadline = None if wake else loop.time() + start_seconds
    vad = VadOptions(
        threshold=0.35, min_speech_duration_ms=120, min_silence_duration_ms=250, speech_pad_ms=0,
    )
    recent = deque(maxlen=32)
    recording = bytearray()
    frames = 0
    last_speech = None

    async def transcribe_wake(pcm, selected_model, *, short=False):
        return await asyncio.to_thread(
            transcribe_pcm, await asyncio.shield(selected_model), pcm,
            normalize=True, wake=True, desktop=True, wake_only=short,
        )

    try:
        while not finish.is_set() and (deadline is None or loop.time() < deadline):
            if pending_wake is not None and pending_wake.done():
                transcript = pending_wake.result()
                pending_wake = None
                if waiting and wake_end is None and (match := WAKE_WORD.match(transcript)):
                    emit("wake_detected")
                    if command := transcript[match.end():].strip():
                        emit("transcript", text=command)
                        return
                    waiting = False
                    deadline = loop.time() + (DESKTOP_UTTERANCE_SECONDS if last_speech else DESKTOP_START_SECONDS)

            read_timeout = 3 if deadline is None else min(3, deadline - loop.time())
            try:
                frame = await asyncio.wait_for(process.stdout.readexactly(frame_size), read_timeout)
            except asyncio.IncompleteReadError as exc:
                raise RuntimeError("PipeWire stopped recording. Check the selected microphone.") from exc
            except TimeoutError:
                if deadline is not None and loop.time() >= deadline:
                    break
                raise RuntimeError("PipeWire did not deliver microphone audio.") from None

            if frames == 0:
                emit("armed" if waiting else "listening")
            frames += 1
            samples_read = frames * DESKTOP_FRAME_SAMPLES
            recent.append(frame)
            if (waiting or follow_up) and detector and wake_end is None:
                detector.process_raw(frame)
                if detector.hyp():
                    segments = detector.seg() or ()
                    segment = next((part for part in segments if part.word.strip() in {
                        "jarvis", "jarvis(2)", "ultron", "ultron(2)",
                    }), None)
                    wake_end = samples_read
                    if segment:
                        end = detector_offset + (segment.end_frame + 1) * (SAMPLE_RATE // 100)
                        wake_end = min(end, samples_read)
                    deadline = loop.time() + DESKTOP_UTTERANCE_SECONDS
                    emit("wake_detected")
            if not waiting or last_speech is not None or wake_end is not None:
                recording.extend(frame)
            if frames % 4 == 0:
                pcm = b"".join(recent)
                samples = pcm_samples(pcm, normalize=True)
                speech = get_speech_timestamps(samples, vad_options=vad)
                if speech:
                    end = samples_read - len(samples) + speech[-1]["end"]
                    if last_speech is None:
                        recording[:] = pcm
                        last_speech = end
                        if not waiting:
                            deadline = loop.time() + DESKTOP_UTTERANCE_SECONDS
                    else:
                        last_speech = max(last_speech, end)
                    dictating = not waiting and not follow_up
                    inline = wake_end is not None and last_speech > wake_end + SAMPLE_RATE // 2
                    if model is None and (dictating or inline):
                        model = asyncio.create_task(asyncio.to_thread(load_whisper, desktop=True))

            utterance_end = max(last_speech or 0, wake_end or 0)
            if not utterance_end:
                continue
            paused = samples_read - utterance_end >= DESKTOP_PAUSE_SAMPLES
            if not paused and len(recording) < DESKTOP_UTTERANCE_SECONDS * SAMPLE_RATE * 2:
                continue
            # A detected name on its own opens the next turn without waiting
            # for Whisper. An inline command still gets the full transcription.
            if wake_end is not None and (last_speech or 0) <= wake_end + SAMPLE_RATE // 5:
                waiting = False
                follow_up = False
                recent.clear()
                recording.clear()
                last_speech = wake_end = None
                deadline = loop.time() + DESKTOP_START_SECONDS
                continue
            if not waiting and not follow_up:
                break

            if waiting and wake_end is None:
                if pending_wake is None:
                    if wake_model is None:
                        wake_model = asyncio.create_task(asyncio.to_thread(load_whisper, wake_only=True))
                    pending_wake = asyncio.create_task(transcribe_wake(bytes(recording), wake_model, short=True))
                recording.clear()
                recent.clear()
                last_speech = None
                continue

            if follow_up and wake_end is None:
                emit("transcribing")
            short = wake_end is not None and utterance_end - wake_end <= SAMPLE_RATE // 2
            if short:
                if wake_model is None:
                    wake_model = asyncio.create_task(asyncio.to_thread(load_whisper, wake_only=True))
                transcript = await transcribe_wake(bytes(recording), wake_model, short=True)
            else:
                if model is None:
                    model = asyncio.create_task(asyncio.to_thread(load_whisper, desktop=True))
                transcript = await transcribe_wake(bytes(recording), model)
            if match := WAKE_WORD.match(transcript):
                transcript = transcript[match.end():].strip()
                if transcript:
                    emit("transcript", text=transcript)
                    return
                waiting = follow_up = False
                deadline = loop.time() + DESKTOP_START_SECONDS
                if wake_end is None:
                    emit("wake_detected")
            elif follow_up:
                if transcript:
                    emit("transcript", text=transcript)
                    return
                break
            elif len(transcript.split()) <= 2:
                # A confident acoustic hit can arm the next turn even if Whisper
                # misspelled the name. Only a recognized prefix can send inline text.
                waiting = False
                deadline = loop.time() + DESKTOP_START_SECONDS
            else:
                detector.end_utt()
                detector.start_utt()
                detector_offset = samples_read
                deadline = None
                emit("armed")
            recent.clear()
            recording.clear()
            last_speech = wake_end = None

    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        await process.stdout.read()
        await process.wait()
        if pending_wake is not None:
            pending_wake.cancel()
            await asyncio.gather(pending_wake, return_exceptions=True)
        if wake_model is not None:
            wake_model.cancel()
            await asyncio.gather(wake_model, return_exceptions=True)
        if model is not None and (waiting or not recording):
            model.cancel()
            await asyncio.gather(model, return_exceptions=True)

    if not waiting and recording and (last_speech is not None or finish.is_set()):
        emit("transcribing")
        whisper = await model if model is not None else await asyncio.to_thread(load_whisper, desktop=True)
        transcript = await asyncio.to_thread(
            transcribe_pcm, whisper, bytes(recording), normalize=True, desktop=True,
        )
        if transcript:
            emit("transcript", text=transcript)
            return
    emit("empty")


def desktop_voice(args: list[str]) -> int:
    def emit(event: str, **fields: Any) -> None:
        print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)

    async def run() -> None:
        task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        if args[0] == "say":
            if await speak(sys.stdin.read(32_000), voice=desktop_voice_model(), voice_stop=True,
                           on_audio=lambda levels: emit("speech_audio", rate=LEVEL_RATE, levels=levels)):
                emit("speech_stopped")
        else:
            finish = asyncio.Event()
            fd = sys.stdin.fileno()
            control_pipe = stat.S_ISFIFO(os.fstat(fd).st_mode)

            def receive_control():
                data = os.read(fd, 64)
                if b"finish" in data.splitlines():
                    finish.set()
                if not data or finish.is_set():
                    loop.remove_reader(fd)

            if control_pipe:
                loop.add_reader(fd, receive_control)
            try:
                await listen_desktop("--wake" in args, emit, finish, follow_up="--follow-up" in args)
            finally:
                if control_pipe:
                    loop.remove_reader(fd)

    checks = readiness()
    required = ("playback", "speech") if args[0] == "say" else ("microphone", "transcription")
    try:
        if missing := [name for name in required if not checks[name]]:
            raise RuntimeError(f"Unavailable: {', '.join(missing)}. Run @jarvis voice setup and check PipeWire.")
        asyncio.run(run())
    except asyncio.CancelledError:
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        emit("error", text=str(exc))
        return 1
    return 0


def voice_style() -> str:
    style = os.environ.get("LOCALMIND_VOICE_STYLE", "")
    return style if style in VOICE_STYLES else "natural"


def style_samples(samples, rate: int, style: str):
    """Shape float speech samples into the selected assistant voice."""
    import numpy as np

    if style not in {"jarvis", "ultron"} or not len(samples):
        return samples
    if style == "ultron":
        return _ultron(samples, rate)
    shaped = _echoes(samples, rate, ((0.0032, 0.16), (0.023, 0.09)))
    shaped = np.tanh(shaped * 1.15)
    peak = float(np.abs(shaped).max())
    return shaped * (min(0.92, float(np.abs(samples).max()) * 1.1) / peak) if peak else shaped


ULTRON_PITCH = 0.84


def _echoes(samples, rate: int, echoes):
    import numpy as np

    dry = np.concatenate((samples, np.zeros(int(rate * 0.06))))
    shaped = dry.copy()
    for delay, gain in echoes:
        offset = int(rate * delay)
        shaped[offset:] += dry[:-offset] * gain
    return shaped


def _ultron(samples, rate: int):
    """A deep, metallic voice that stays as loud as the original and never clips."""
    import numpy as np

    # Reading the samples slower lowers the pitch. The speech was synthesized
    # faster by the same factor, so its pace stays natural. Doing it on the
    # spectrum adds none of the hiss that interpolating between samples does.
    margin = int(rate * 0.02)
    padded = np.concatenate((np.zeros(margin), samples, np.zeros(margin)))
    length = round(len(padded) / ULTRON_PITCH)
    spectrum = np.fft.rfft(padded)
    pitch = np.fft.rfftfreq(length, 1 / rate)[:len(spectrum)]
    # More chest below 180 Hz, less edge above 5 kHz.
    tone = (1 + 0.35 / (1 + (pitch / 180) ** 2)) / np.sqrt(1 + (pitch / 5000) ** 4)
    deep = np.fft.irfft(spectrum * tone, length) * (length / len(padded))
    shaped = _echoes(deep, rate, ((0.0061, 0.20), (0.0127, 0.13), (0.041, 0.06)))
    loudness = float(np.sqrt((shaped ** 2).mean()))
    if not loudness:
        return shaped
    shaped *= float(np.sqrt((samples ** 2).mean())) / loudness
    # Only rare peaks reach the bend; all other speech passes unchanged.
    level, knee = np.abs(shaped), 0.7
    bent = knee + (0.95 - knee) * np.tanh((level - knee) / (0.95 - knee))
    shaped = np.where(level > knee, np.sign(shaped) * bent, shaped)
    fade = np.linspace(0, 1, max(2, int(rate * 0.005)))
    shaped[:len(fade)] *= fade
    shaped[-len(fade):] *= fade[::-1]
    return shaped


def style_wav(audio: Path, style: str) -> None:
    import numpy as np

    with wave.open(str(audio), "rb") as source:
        params, pcm = source.getparams(), source.readframes(source.getnframes())
    if params.nchannels != 1 or params.sampwidth != 2:
        return
    shaped = style_samples(np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768, params.framerate, style)
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(params.framerate)
        output.writeframes((np.clip(shaped, -1, 1) * 32767).astype("<i2").tobytes())


def audio_levels(audio: Path) -> list[float]:
    """Loudness from 0 to 1 at LEVEL_RATE, for animating speech."""
    try:
        import numpy as np

        with wave.open(str(audio), "rb") as source:
            if source.getsampwidth() != 2 or source.getnchannels() != 1:
                return []
            size = source.getframerate() // LEVEL_RATE
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(np.float64)
    except (ImportError, OSError, EOFError, wave.Error):
        return []
    if len(samples) < size:
        return []
    frames = samples[:len(samples) // size * size].reshape(-1, size)
    loudness = np.sqrt((frames ** 2).mean(axis=1))
    peak = float(loudness.max())
    # The square root keeps quiet syllables visible.
    return [round(float(value), 2) for value in np.sqrt(loudness / peak)] if peak else [0.0] * len(loudness)


def synthesize_file(text: str, audio: Path) -> None:
    from piper import PiperVoice

    voice = PiperVoice.load(PIPER)
    with wave.open(str(audio), "wb") as output:
        voice.synthesize_wav(text, output)


async def _run(*argv: str, text: str | None = None, timeout: float) -> str:
    process = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE if text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True,
    )
    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate(text.encode() if text is not None else None)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
    if process.returncode:
        detail = stderr.decode(errors="replace").strip().splitlines()
        raise RuntimeError(detail[-1][:360] if detail else f"{Path(argv[0]).name} exited with status {process.returncode}.")
    return stdout.decode(errors="replace").strip()


async def _record(audio: Path, stop: asyncio.Event) -> None:
    process = await asyncio.create_subprocess_exec(
        "pw-record", "--raw", f"--rate={SAMPLE_RATE}", "--channels=1", "--format=s16", "-",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True,
    )
    gate = SilenceGate()

    async def capture_audio() -> None:
        with wave.open(str(audio), "wb") as output:
            output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            while True:
                try:
                    frame = await process.stdout.readexactly(FRAME_SAMPLES * 2)
                except asyncio.IncompleteReadError as exc:
                    output.writeframesraw(exc.partial[:len(exc.partial) // 2 * 2])
                    return
                output.writeframesraw(frame)
                if gate.feed(frame):
                    return

    capture = asyncio.create_task(capture_audio())
    stopping = asyncio.create_task(stop.wait())
    errors = asyncio.create_task(process.stderr.read())
    try:
        finished, _pending = await asyncio.wait(
            (capture, stopping), timeout=MAX_RECORD_SECONDS, return_when=asyncio.FIRST_COMPLETED,
        )
        if capture in finished:
            capture.result()
            if process.stdout.at_eof() and await asyncio.wait_for(process.wait(), timeout=2):
                error = (await errors).decode(errors="replace").strip()
                raise RuntimeError(error[:360] or "PipeWire could not record audio.")
    finally:
        stopping.cancel()
        capture.cancel()
        await asyncio.gather(capture, stopping, return_exceptions=True)
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.send_signal(signal.SIGINT)
        try:
            async with asyncio.timeout(2):
                await process.stdout.read()
                await process.wait()
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.stdout.read()
            await process.wait()
        await errors


async def record_and_transcribe(stop: asyncio.Event, on_transcribing: Callable[[], None]) -> str:
    with tempfile.TemporaryDirectory(prefix="localmind-mic-", dir=os.environ.get("XDG_RUNTIME_DIR")) as directory:
        audio = Path(directory) / "voice.wav"
        await _record(audio, stop)
        if not audio.is_file() or audio.stat().st_size < 1600:
            return ""
        on_transcribing()
        return await _run(sys.executable, str(Path(__file__).resolve()), "transcribe", str(audio), timeout=45)


async def speech_routes() -> tuple[str | None, str | None]:
    source = os.environ.get("LOCALMIND_MIC_TARGET") or None
    if source not in {"dmon.voice_mic", "graphite.clean_mic"}:
        return source, None
    try:
        graph = json.loads(await _run("pw-dump", timeout=1))
    except (OSError, ValueError, RuntimeError, TimeoutError):
        return source, None
    nodes = {(item.get("info") or {}).get("props", {}).get("node.name") for item in graph}
    if {"graphite.clean_mic", "graphite.clean_mic.sink"} <= nodes:
        return "graphite.clean_mic", "graphite.clean_mic.sink"
    return source, None


async def listen_for_stop(source: str | None, echo_contains_stop: Callable[[], bool]) -> bool:
    if not importlib.util.find_spec("pocketsphinx"):
        return False
    from pocketsphinx import Decoder

    try:
        decoder = Decoder(keyphrase="stop", kws_threshold=1e-10, kws_delay=5, loglevel="ERROR")
        decoder.start_utt()
        recorder = await asyncio.create_subprocess_exec(
            "pw-record", "--raw", "--rate=16000", "--channels=1", "--format=s16",
            *([f"--target={source}"] if source else []), "-",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except (OSError, RuntimeError):
        return False
    try:
        while True:
            frame = await asyncio.wait_for(recorder.stdout.readexactly(DESKTOP_FRAME_SAMPLES * 2), 3)
            decoder.process_raw(frame)
            if decoder.hyp():
                if not echo_contains_stop():
                    return True
                decoder.end_utt()
                decoder.start_utt()
    except (asyncio.IncompleteReadError, TimeoutError):
        return False
    finally:
        if recorder.returncode is None:
            with suppress(ProcessLookupError):
                recorder.kill()
        await recorder.stdout.read()
        await recorder.wait()


async def speak(
    markdown: str, *, voice: Path = PIPER, voice_stop: bool = False,
    on_audio: Callable[[list[float]], None] | None = None,
) -> bool:
    text = speech_text(markdown)
    if not text:
        return False
    async def once():
        yield text

    return await speak_stream(once(), voice=voice, voice_stop=voice_stop, on_audio=on_audio)


async def speak_stream(
    chunks: AsyncIterator[str], *, voice: Path = PIPER, preload: bool = False,
    on_playing: Callable[[], None] | None = None, voice_stop: bool = False,
    on_audio: Callable[[list[float]], None] | None = None,
) -> bool:
    """Prepare the next sentence while PipeWire plays the current one."""
    first = None if preload else await anext(chunks, None)
    if not preload and first is None:
        return False
    worker = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "synthesize-stream", str(voice), voice_style(),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
    )
    try:
        with tempfile.TemporaryDirectory(prefix="localmind-speech-", dir=os.environ.get("XDG_RUNTIME_DIR")) as directory:
            ready: asyncio.Queue[tuple[Path, str] | Exception | None] = asyncio.Queue(maxsize=1)
            playing = asyncio.Event()
            active_text = ""
            source, sink = await speech_routes() if voice_stop else (None, None)

            async def synthesize(text: str, audio: Path) -> None:
                request = json.dumps({"text": text, "path": str(audio)}).encode() + b"\n"
                worker.stdin.write(request)
                async with asyncio.timeout(35):
                    await worker.stdin.drain()
                    if await worker.stdout.readline() != b"ready\n":
                        raise RuntimeError("The local speech model did not produce audio.")

            async def prepare():
                try:
                    text = first if first is not None else await anext(chunks, None)
                    index = 0
                    while text is not None:
                        audio = Path(directory) / f"reply-{index}.wav"
                        await synthesize(text, audio)
                        await ready.put((audio, text))
                        index += 1
                        text = await anext(chunks, None)
                except Exception as error:
                    await ready.put(error)
                else:
                    await ready.put(None)

            async def play():
                nonlocal active_text
                while (item := await ready.get()) is not None:
                    if isinstance(item, Exception):
                        raise item
                    audio, active_text = item
                    if not playing.is_set() and on_playing:
                        on_playing()
                    playing.set()
                    if on_audio and (levels := audio_levels(audio)):
                        on_audio(levels)
                    await _run("pw-play", *([f"--target={sink}"] if sink else []), str(audio), timeout=150)
                    audio.unlink(missing_ok=True)

            async def detect_stop():
                await playing.wait()
                return await listen_for_stop(source, lambda: bool(re.search(r"\bstop\b", active_text, re.I)))

            producer = asyncio.create_task(prepare())
            player = asyncio.create_task(play())
            interrupter = asyncio.create_task(detect_stop()) if voice_stop else None
            try:
                if interrupter:
                    done, _ = await asyncio.wait((player, interrupter), return_when=asyncio.FIRST_COMPLETED)
                    if interrupter in done and interrupter.result():
                        return True
                await player
                return False
            finally:
                tasks = (producer, player, interrupter) if interrupter else (producer, player)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if worker.returncode is None:
            with suppress(ProcessLookupError):
                worker.kill()
        await worker.wait()


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "setup":
        setup_models(accurate=args == ["--accurate"])
    elif command == "transcribe":
        print(transcribe_file(Path(args[0])))
    elif command == "synthesize":
        synthesize_file(sys.stdin.read(), Path(args[0]))
    elif command == "synthesize-stream":
        from piper import PiperVoice, SynthesisConfig

        model_path = Path(args[0]) if args else PIPER
        voice = PiperVoice.load(model_path)
        style = args[1] if len(args) > 1 else "natural"
        pace = (0.95 if model_path == RYAN else 1.0) * (ULTRON_PITCH if style == "ultron" else 1.0)
        settings = SynthesisConfig(length_scale=pace) if pace != 1.0 else None
        for line in sys.stdin:
            request = json.loads(line)
            with wave.open(request["path"], "wb") as output:
                voice.synthesize_wav(request["text"], output, syn_config=settings)
            if style != "natural":
                style_wav(Path(request["path"]), style)
            print("ready", flush=True)
