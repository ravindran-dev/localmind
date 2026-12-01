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
import sys
import tempfile
import wave
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from pathlib import Path

DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "localmind/voice"
WHISPER = DATA / "whisper-base"
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
PIPER_PATH = "en/en_US/lessac/medium/en_US-lessac-medium.onnx"
PIPER = DATA / "piper" / PIPER_PATH
MAX_RECORD_SECONDS = 30
SAMPLE_RATE = 16000
FRAME_SAMPLES = 1600
SENTENCE_END = re.compile(r"[.!?…](?:[\"'”’)]*)(?=\s)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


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
    snapshot_download(
        "rhasspy/piper-voices", revision="7d1912925c997866f80a3948d2122926c87a6058",
        local_dir=DATA / "piper", allow_patterns=[
            PIPER_PATH, PIPER_PATH + ".json", str(Path(PIPER_PATH).parent / "MODEL_CARD"),
        ], token=False,
    )


def speech_text(markdown: str) -> str:
    text = re.sub(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}\1[ \t]*$|\Z)", "", markdown)
    text = re.sub(r"!?\[([^\]]+)\]\([^\n)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"(?m)^\s*(?:[#>]+|[-*+])\s+", "", text)
    text = " ".join(text.replace("`", "").replace("**", "").split())
    if len(text) > 1800:
        return text[:1800].rsplit(" ", 1)[0]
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

    def __init__(self) -> None:
        self.pending = ""
        self.fence = ""
        self.remaining = 1800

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
            else:
                break
            plain = speech_text(segment)[:self.remaining]
            if plain:
                chunks.append(plain)
                self.remaining -= len(plain)
        return chunks


def transcribe_file(audio: Path) -> str:
    os.environ["HF_HUB_OFFLINE"] = "1"
    import numpy as np
    from faster_whisper import WhisperModel

    with wave.open(str(audio), "rb") as recording:
        if (recording.getframerate(), recording.getnchannels(), recording.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Dictation requires 16 kHz mono PCM audio.")
        frames = recording.readframes((MAX_RECORD_SECONDS + 1) * 16000)
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    model = WhisperModel(str(WHISPER), device="cpu", compute_type="int8", local_files_only=True)
    segments, _info = model.transcribe(samples, beam_size=1, vad_filter=True,
                                       condition_on_previous_text=False)
    return " ".join(segment.text.strip() for segment in segments).strip()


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


async def speak(markdown: str) -> None:
    text = speech_text(markdown)
    if not text:
        return
    async def once():
        yield text

    await speak_stream(once())


async def speak_stream(chunks: AsyncIterator[str]) -> None:
    """Keep the voice model loaded and play each completed sentence in order."""
    async for first in chunks:
        break
    else:
        return
    worker = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "synthesize-stream",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
    )
    try:
        with tempfile.TemporaryDirectory(prefix="localmind-speech-", dir=os.environ.get("XDG_RUNTIME_DIR")) as directory:
            audio = Path(directory) / "reply.wav"

            async def play(text: str) -> None:
                request = json.dumps({"text": text, "path": str(audio)}).encode() + b"\n"
                worker.stdin.write(request)
                async with asyncio.timeout(35):
                    await worker.stdin.drain()
                    if await worker.stdout.readline() != b"ready\n":
                        raise RuntimeError("The local speech model did not produce audio.")
                await _run("pw-play", str(audio), timeout=150)

            await play(first)
            async for chunk in chunks:
                await play(chunk)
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
        from piper import PiperVoice

        voice = PiperVoice.load(PIPER)
        for line in sys.stdin:
            request = json.loads(line)
            with wave.open(request["path"], "wb") as output:
                voice.synthesize_wav(request["text"], output)
            print("ready", flush=True)
