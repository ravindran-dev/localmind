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

DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "localmind/voice"
WHISPER = DATA / "whisper-base"
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
PIPER_PATH = "en/en_US/lessac/medium/en_US-lessac-medium.onnx"
PIPER = DATA / "piper" / PIPER_PATH
RYAN_PATH = "en/en_US/ryan/medium/en_US-ryan-medium.onnx"
RYAN = DATA / "piper" / RYAN_PATH
MAX_RECORD_SECONDS = 30
SAMPLE_RATE = 16000
FRAME_SAMPLES = 1600
DESKTOP_START_SECONDS = 8
DESKTOP_UTTERANCE_SECONDS = 15
DESKTOP_PAUSE_SAMPLES = int(SAMPLE_RATE * 0.85)
SENTENCE_END = re.compile(r"[.!?…](?:[\"'”’)]*)(?=\s)")
WAKE_WORD = re.compile(
    r"^\W*(?:(?:hey|hi|okay|ok)[ ,]+)?(?:jarvis|jervis|jar vice)\b[\s,.!?:;–—-]*",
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


def setup_models() -> None:
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import snapshot_download

    DATA.mkdir(parents=True, mode=0o700, exist_ok=True)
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


def load_whisper():
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper import WhisperModel

    return WhisperModel(str(WHISPER), device="cpu", compute_type="int8", local_files_only=True)


def pcm_samples(pcm: bytes, *, normalize: bool = False):
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if normalize and samples.size:
        peak = np.abs(samples).max()
        if 0 < peak < 0.45:
            samples *= min(24, 0.45 / peak)
    return samples


def transcribe_pcm(model, pcm: bytes, *, normalize: bool = False, wake: bool = False) -> str:
    samples = pcm_samples(pcm, normalize=normalize)
    options = {"vad_parameters": {"threshold": 0.35}} if normalize else {}
    if wake:
        options["hotwords"] = "Jarvis"
    segments, _info = model.transcribe(
        samples, beam_size=1, vad_filter=True, condition_on_previous_text=False, **options,
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def transcribe_file(audio: Path) -> str:
    with wave.open(str(audio), "rb") as recording:
        if (recording.getframerate(), recording.getnchannels(), recording.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Dictation requires 16 kHz mono PCM audio.")
        frames = recording.readframes((MAX_RECORD_SECONDS + 1) * SAMPLE_RATE)
    return transcribe_pcm(load_whisper(), frames)


async def listen_desktop(wake: bool, emit: Callable[..., None], finish: asyncio.Event) -> None:
    """Keep one capture stream open and transcribe speech segments locally."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    model = load_whisper()
    detector = None
    if wake and importlib.util.find_spec("pocketsphinx"):
        from pocketsphinx import Decoder

        detector = Decoder(keyphrase="jarvis", kws_threshold=1e-10, loglevel="ERROR")
        detector.start_utt()
    process = await asyncio.create_subprocess_exec(
        "pw-record", "--raw", f"--rate={SAMPLE_RATE}", "--channels=1", "--format=s16", "-",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    loop = asyncio.get_running_loop()
    frame_size = FRAME_SAMPLES * 2
    waiting = wake
    woken = False
    deadline = None if wake else loop.time() + DESKTOP_START_SECONDS
    vad = VadOptions(
        threshold=0.35, min_speech_duration_ms=120, min_silence_duration_ms=250, speech_pad_ms=0,
    )
    recent = deque(maxlen=16)
    recording = bytearray()
    frames = 0
    last_speech = None
    try:
        while not finish.is_set() and (deadline is None or loop.time() < deadline):
            read_timeout = 3 if deadline is None else min(3, deadline - loop.time())
            try:
                frame = await asyncio.wait_for(process.stdout.readexactly(frame_size), read_timeout)
            except asyncio.IncompleteReadError as exc:
                raise RuntimeError("PipeWire stopped recording. Check the default microphone.") from exc
            except TimeoutError:
                if deadline is not None and loop.time() >= deadline:
                    break
                raise RuntimeError("PipeWire did not deliver microphone audio.") from None

            if frames == 0:
                emit("armed" if waiting else "listening")
            frames += 1
            recent.append(frame)
            if waiting and detector and not woken:
                detector.process_raw(frame)
                if detector.hyp():
                    woken = True
                    deadline = loop.time() + DESKTOP_START_SECONDS
                    emit("listening")
            if not waiting or last_speech is not None:
                recording.extend(frame)
            if frames % 3 == 0:
                pcm = b"".join(recent)
                samples = pcm_samples(pcm, normalize=True)
                speech = get_speech_timestamps(samples, vad_options=vad)
                if speech:
                    end = frames * FRAME_SAMPLES - len(samples) + speech[-1]["end"]
                    if last_speech is None:
                        recording[:] = pcm
                        last_speech = end
                        if not waiting:
                            deadline = loop.time() + DESKTOP_UTTERANCE_SECONDS
                    else:
                        last_speech = max(last_speech, end)

            if last_speech is None:
                continue
            paused = frames * FRAME_SAMPLES - last_speech >= DESKTOP_PAUSE_SAMPLES
            if not paused and len(recording) < DESKTOP_UTTERANCE_SECONDS * SAMPLE_RATE * 2:
                continue
            if not waiting:
                break

            transcript = await asyncio.to_thread(
                transcribe_pcm, model, bytes(recording), normalize=True, wake=True,
            )
            if match := WAKE_WORD.match(transcript):
                transcript = transcript[match.end():].strip()
                if transcript:
                    emit("transcript", text=transcript)
                    return
                waiting = False
                deadline = loop.time() + DESKTOP_START_SECONDS
                if not woken:
                    emit("listening")
            elif woken and len(transcript.split()) <= 2:
                # A confident acoustic hit can arm the next turn even if Whisper
                # misspelled the name. Only a recognized prefix can send inline text.
                waiting = False
                deadline = loop.time() + DESKTOP_START_SECONDS
            elif woken:
                detector.end_utt()
                detector.start_utt()
                woken = False
                deadline = None
                emit("armed")
            recent.clear()
            recording.clear()
            last_speech = None

    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        await process.stdout.read()
        await process.wait()

    if recording and not waiting:
        emit("transcribing")
        transcript = transcribe_pcm(model, bytes(recording), normalize=True)
        if transcript:
            emit("transcript", text=transcript)
            return
    emit("empty")


def desktop_voice(args: list[str]) -> int:
    def emit(event: str, **fields: str) -> None:
        print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)

    async def run() -> None:
        task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        if args[0] == "say":
            await speak(sys.stdin.read(32_000), voice=desktop_voice_model())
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
                await listen_desktop("--wake" in args, emit, finish)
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


async def speak(markdown: str, *, voice: Path = PIPER) -> None:
    text = speech_text(markdown)
    if not text:
        return
    async def once():
        yield text

    await speak_stream(once(), voice=voice)


async def speak_stream(
    chunks: AsyncIterator[str], *, voice: Path = PIPER, preload: bool = False,
    on_playing: Callable[[], None] | None = None,
) -> None:
    """Keep the voice model loaded and play each completed sentence in order."""
    first = None if preload else await anext(chunks, None)
    if not preload and first is None:
        return
    worker = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "synthesize-stream", str(voice),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
    )
    try:
        with tempfile.TemporaryDirectory(prefix="localmind-speech-", dir=os.environ.get("XDG_RUNTIME_DIR")) as directory:
            audio = Path(directory) / "reply.wav"

            async def play(text: str, *, first: bool = False) -> None:
                request = json.dumps({"text": text, "path": str(audio)}).encode() + b"\n"
                worker.stdin.write(request)
                async with asyncio.timeout(35):
                    await worker.stdin.drain()
                    if await worker.stdout.readline() != b"ready\n":
                        raise RuntimeError("The local speech model did not produce audio.")
                if first and on_playing:
                    on_playing()
                await _run("pw-play", str(audio), timeout=150)

            started = False
            if first is not None:
                await play(first, first=True)
                started = True
            async for chunk in chunks:
                await play(chunk, first=not started)
                started = True
    finally:
        if worker.returncode is None:
            with suppress(ProcessLookupError):
                worker.kill()
        await worker.wait()


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "setup":
        setup_models()
    elif command == "transcribe":
        print(transcribe_file(Path(args[0])))
    elif command == "synthesize":
        synthesize_file(sys.stdin.read(), Path(args[0]))
    elif command == "synthesize-stream":
        from piper import PiperVoice, SynthesisConfig

        model_path = Path(args[0]) if args else PIPER
        voice = PiperVoice.load(model_path)
        settings = SynthesisConfig(length_scale=0.95) if model_path == RYAN else None
        for line in sys.stdin:
            request = json.loads(line)
            with wave.open(request["path"], "wb") as output:
                voice.synthesize_wav(request["text"], output, syn_config=settings)
            print("ready", flush=True)
