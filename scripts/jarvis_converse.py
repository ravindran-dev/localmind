"""Talk with JARVIS the way people talk to each other.

One process keeps the microphone, Whisper and Piper open for a whole
conversation, so listening, thinking and speaking overlap. Anyone in the room
can cut in, add to what they said, nod along, or talk while a task runs.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
import re
import signal
import sys
import tempfile
import time
import uuid
import wave
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from scripts import jarvis_voice as voice

RATE = voice.SAMPLE_RATE
FRAME = voice.DESKTOP_FRAME_SAMPLES
GUESS_AFTER = 0.3
MAX_UTTERANCE = 25
IDLE_SECONDS = 25
GROUP_IDLE_SECONDS = 600
HOST_SECONDS = 1.5
AGENT = "/api/jarvis/agent"

NAME = re.compile(r"\b(?:jarvis|jervis|jar vice|ultron)\b", re.I)


def _whole(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?:(?:please|okay|ok|hey|no|and)[ ,]+)?(?:{pattern})(?:[ ,]+(?:please|now|thanks))?", re.I)


# Sounds people make to show they are listening. They are not a turn.
BACKCHANNEL = re.compile(
    r"(?:(?:m+|mm+[ -]?hmm*|hmm+|uh[ -]?huh|yeah|yep|yes|right|ok|okay|sure|i see|got it|cool|nice|wow|really|oh|ah|"
    r"true|exactly|great|good|haha|ha)[ ,.!?-]*){1,3}", re.I)
STOP = _whole(r"stop(?: it| that| talking| the task)?|cancel(?: it| that)?|never ?mind|be quiet|shut up|enough|abort")
HOLD = _whole(r"(?:wait|hold on|hang on)(?: up)?(?: (?:a|one|just a) (?:sec|second|moment|minute|bit))?|one (?:sec|second|moment|minute)|(?:give me|just) a (?:sec|second|moment|minute)|pause")
GO_ON = _whole(r"go on|go ahead|continue|carry on|keep going|resume|i'?m back|you were saying")
GOODBYE = _whole(r"(?:good)?bye(?: bye)?|that'?s all|that is all|that'?ll be all|we'?re done|i'?m done|go to sleep|"
                 r"stop listening|thanks,? that'?s all|thank you,? that'?s all")
JOIN = _whole(r"(?:come |you can )?join (?:us|the (?:conversation|chat|discussion))|listen in|(?:just )?listen to us|group mode")
LEAVE = _whole(r"(?:you can )?leave (?:us|the (?:conversation|chat|discussion))|stop listening to us|just me(?: now)?|"
               r"(?:turn off |end )?group mode(?: off)?")
STATUS = _whole(r"what are you (?:doing|up to)|how'?s it going|how is it going|are you (?:done|there|finished|still there)(?: yet)?|"
                r"is it done(?: yet)?|what'?s (?:happening|taking so long)|how (?:long|much longer).{0,20}|status")
NO = _whole(r"no|nope|don'?t(?: do (?:it|that))?|cancel")
YES = _whole(r"(?:(?:yes|yeah|yep|sure|allow(?: it)?|approve(?: it)?|go ahead|do it|ok|okay|fine)[ ]?){1,3}")
# Whisper invents these from breathing and room noise.
_INVENTED = {"you", "thanks for watching", "thank you for watching", "subtitles by the amara org community"}
_UNFINISHED = re.compile(
    r"(?:\b(?:and|but|or|so|because|if|when|then|the|a|an|to|of|for|with|in|on|at|my|your|is|are|was|that|which|like|"
    r"um+|uh+|er+|also|can you|could you|i want|i need)|,|\.\.\.|…|-)\s*$", re.I)
_FILLERS = ("Let me check.", "One moment.", "Let me look.", "On it.")


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s']", " ", text.replace("’", "'")).split())


def says(pattern: re.Pattern[str], text: str) -> bool:
    return bool(pattern.fullmatch(plain(text)))


def without_name(text: str) -> str:
    match = voice.WAKE_WORD.match(text)
    return (text[match.end():] if match else text).strip()


def pause_needed(text: str) -> float:
    """Seconds of quiet that end a turn. People leave longer gaps mid-thought."""
    text = text.strip()
    if not text or says(BACKCHANNEL, text) or says(STOP, text) or says(HOLD, text):
        return GUESS_AFTER
    if _UNFINISHED.search(text):
        return 1.5
    return 0.55 if text[-1] in ".?!" else 0.8


def is_echo(text: str, spoken: str) -> bool:
    """Whether the microphone probably heard JARVIS itself."""
    heard, said = plain(text).lower().split(), plain(spoken).lower().split()
    if len(heard) < 3 or not said:
        return False
    pairs = set(zip(said, said[1:]))
    return sum(pair in pairs for pair in zip(heard, heard[1:])) >= 0.6 * (len(heard) - 1)


class Ear:
    """Turn a microphone stream into finished turns, transcribing during the pause."""

    def __init__(self, transcribe: Callable[[bytes], Awaitable[str]], find_speech: Callable[[bytes, bool], tuple[int, int] | None],
                 *, on_start: Callable[[], None], on_turn: Callable[[str], None], talking: Callable[[], bool]) -> None:
        self.transcribe, self.find_speech = transcribe, find_speech
        self.on_start, self.on_turn, self.talking = on_start, on_turn, talking

    async def listen(self, frames: AsyncIterator[bytes]) -> None:
        recent: deque[bytes] = deque(maxlen=32)
        recording = bytearray()
        heard = count = guess_end = 0
        last: int | None = None
        guess: asyncio.Task[str] | None = None
        try:
            async for frame in frames:
                count += 1
                heard = count * FRAME
                recent.append(frame)
                if last is not None:
                    recording.extend(frame)
                if count % 4 == 0:
                    pcm = b"".join(recent)
                    talking = self.talking()
                    if span := self.find_speech(pcm, talking):
                        offset = heard - len(pcm) // 2
                        start, end = offset + span[0], offset + span[1]
                        if last is None:
                            # Ask for more evidence before interrupting ourselves.
                            if end - start >= RATE * (0.35 if talking else 0.15):
                                recording[:] = pcm[max(0, span[0] - RATE // 5) * 2:]
                                last = end
                                self.on_start()
                        elif end > last:
                            last = end
                            if guess and last > guess_end + RATE // 6:
                                # They kept talking, so the early transcript is incomplete.
                                guess.cancel()
                                guess = None
                if last is None:
                    continue
                quiet = (heard - last) / RATE
                full = len(recording) >= MAX_UTTERANCE * RATE * 2
                if guess is None and (quiet >= GUESS_AFTER or full):
                    guess, guess_end = asyncio.create_task(self.transcribe(bytes(recording))), last
                if guess and guess.done():
                    text = guess.result()
                    if full or quiet >= pause_needed(text):
                        guess = last = None
                        recording.clear()
                        recent.clear()
                        self.on_turn(text)
        finally:
            if guess:
                guess.cancel()
                await asyncio.gather(guess, return_exceptions=True)


class Mouth:
    """Speak sentences in order. Speech can pause, resume or be dropped at any moment."""

    def __init__(self, synthesize: Callable[[str, Path], Awaitable[None]], play: Callable[[Path], Awaitable[None]],
                 folder: Path, on_audio: Callable[[list[float]], None]) -> None:
        self.synthesize, self.play, self.folder, self.on_audio = synthesize, play, folder, on_audio
        self.texts: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
        self.ready: asyncio.Queue[tuple[int, str, Path | None]] = asyncio.Queue(maxsize=1)
        self.round = self.waiting = self.count = 0
        self.said: list[str] = []
        self.recent: deque[str] = deque(maxlen=4)
        self.current, self.progress = "", 0.0
        self.clip: tuple[float, float, float] | None = None
        self.go, self.halt, self.quiet = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.go.set()
        self.quiet.set()

    @property
    def busy(self) -> bool:
        return self.waiting > 0

    @property
    def paused(self) -> bool:
        return not self.go.is_set()

    def say(self, text: str) -> None:
        if text := voice.speech_text(text):
            self.waiting += 1
            self.quiet.clear()
            self.texts.put_nowait((self.round, text))

    def pause(self) -> None:
        self.go.clear()
        self.halt.set()

    def resume(self) -> None:
        self.halt.clear()
        self.go.set()

    def drop(self) -> None:
        """Forget everything not yet said."""
        self.round += 1
        self.halt.set()
        self.go.set()

    def heard(self) -> str:
        """What listeners have actually heard since the last new_turn()."""
        progress = self.progress
        if self.clip:
            started, position, length = self.clip
            progress = min(1.0, (position + time.monotonic() - started) / length)
        words = self.current.split()
        return " ".join([*self.said, *words[:round(len(words) * progress)]])

    def new_turn(self) -> None:
        self.said.clear()
        self.current, self.progress = "", 0.0

    def _finished(self) -> None:
        self.waiting -= 1
        if not self.waiting:
            self.quiet.set()

    async def run(self) -> None:
        preparing = asyncio.create_task(self._prepare())
        playing = asyncio.create_task(self._play())
        try:
            done, _ = await asyncio.wait((preparing, playing), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            preparing.cancel()
            playing.cancel()
            await asyncio.gather(preparing, playing, return_exceptions=True)

    async def _prepare(self) -> None:
        while True:
            number, text = await self.texts.get()
            audio = None
            if number == self.round:
                self.count += 1
                audio = self.folder / f"say-{self.count}.wav"
                await self.synthesize(text, audio)
            await self.ready.put((number, text, audio))

    async def _play(self) -> None:
        while True:
            number, text, audio = await self.ready.get()
            if audio and number == self.round:
                await self._say_one(number, text, audio)
            if audio:
                audio.unlink(missing_ok=True)
            self._finished()

    async def _say_one(self, number: int, text: str, audio: Path) -> None:
        with wave.open(str(audio), "rb") as source:
            parameters, samples = source.getparams(), source.readframes(source.getnframes())
        levels = voice.audio_levels(audio)
        size = parameters.sampwidth * parameters.nchannels
        length = max(1, len(samples) // size) / parameters.framerate
        position = 0.0
        self.current, self.progress = text, 0.0
        self.recent.append(text)
        while number == self.round and position < length:
            await self.go.wait()
            if number != self.round:
                break
            self.halt.clear()
            clip = audio
            if position:
                clip = audio.with_suffix(".rest.wav")
                with wave.open(str(clip), "wb") as output:
                    output.setparams(parameters)
                    output.writeframes(samples[int(position * parameters.framerate) * size:])
            self.on_audio(levels[int(position * voice.LEVEL_RATE):])
            started = time.monotonic()
            self.clip = started, position, length
            playing = asyncio.create_task(self.play(clip))
            halted = asyncio.create_task(self.halt.wait())
            try:
                await asyncio.wait((playing, halted), return_when=asyncio.FIRST_COMPLETED)
                if playing.done():
                    playing.result()
                    position = length
                else:
                    # Step back a little, so a resumed sentence repeats the clipped word.
                    position = min(length, max(position, position + time.monotonic() - started - 0.3))
            finally:
                self.clip = None
                playing.cancel()
                halted.cancel()
                await asyncio.gather(playing, halted, return_exceptions=True)
                if clip != audio:
                    clip.unlink(missing_ok=True)
            self.progress = position / length
        if self.progress >= 1:
            self.said.append(text)
            self.current, self.progress = "", 0.0


class Conversation:
    """Decide what each thing people say means, given what JARVIS is doing."""

    def __init__(self, client: Any, mouth: Mouth | None, emit: Callable[..., None], request: dict[str, Any], *,
                 host: bool = False, stay: bool = False, duplex: bool = True, clock: Callable[[], float] = time.monotonic) -> None:
        from scripts.jarvis_cli import AgentRelay

        self.client, self.mouth, self.emit, self.request = client, mouth, emit, request
        self.stay, self.asleep = stay, False
        self.host, self.duplex, self.clock, self.new_relay = host, duplex, clock, AgentRelay
        self.turn: asyncio.Task[None] | None = None
        self.relay: AgentRelay | None = None
        self.prompt, self.step = "", ""
        self.working = self.streaming = self.held = self.group = False
        self.cut: dict[str, str] | None = None
        self.overheard: deque[str] = deque(maxlen=10)
        self.over_speech = False
        self.verdicts: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.number = 0
        self.touched = clock()
        self.ended = asyncio.Event()
        self.jobs: set[asyncio.Task[None]] = set()

    # --- Speaking

    @property
    def talking(self) -> bool:
        return bool(self.mouth and self.mouth.busy and not self.mouth.paused)

    def say(self, text: str) -> None:
        if self.mouth:
            self.mouth.say(text)

    def _resume(self) -> None:
        if self.mouth and self.mouth.paused and not self.held:
            self.mouth.resume()
            if self.mouth.busy:
                self.emit("speaking")
                return
        self._show_state()

    def _show_state(self) -> None:
        if self.relay and self.relay.approval:
            return
        if self.held:
            self.emit("held")
        elif self.streaming:
            self.emit("thinking")
        elif not (self.mouth and self.mouth.busy):
            self._listening()

    def _listening(self) -> None:
        self.emit("asleep") if self.asleep else self.emit("listening", group=self.group)

    def rest(self) -> None:
        """After a quiet spell or a goodbye, either finish or wait to hear the name again."""
        if not self.stay:
            self.ended.set()
            return
        self.asleep, self.group = True, False
        self.overheard.clear()
        self._listening()

    # --- Hearing

    def speech_started(self) -> None:
        self.touched = self.clock()
        self.over_speech = self.talking
        if self.talking and self.duplex:
            # Fall silent at once, as a person would. A nod or a cough resumes the sentence.
            self.mouth.pause()
        if not self.asleep and (not self.over_speech or self.duplex):
            self.emit("hearing")

    async def heard(self, text: str, *, typed: bool = False) -> None:
        self.touched = self.clock()
        text = " ".join(text.split())
        named = typed or bool(NAME.search(text))
        words = text if typed else without_name(text)
        over_speech, self.over_speech = self.over_speech, False
        if self.asleep:
            if not named:
                return
            self.asleep = False
        if not typed:
            if not text or plain(text).lower() in _INVENTED:
                self._resume()
                return
            if self.mouth and over_speech and is_echo(text, " ".join(self.mouth.recent)):
                self._resume()
                return
            # Without echo cancelling, speech over playback counts only if it is clearly for us.
            if over_speech and not self.duplex and not (named or says(STOP, words)):
                return
        if not words:
            await self.stop()
            return
        busy = self.streaming or bool(self.mouth and self.mouth.busy)
        asked = bool(self.relay and self.relay.approval)
        if busy and says(STOP, words):
            await self.stop()
            return
        if self.group and not named:
            self.overheard.append(text[:300])
            self.emit("overheard", text=text)
            self._resume()
            return
        if says(GOODBYE, words):
            await self.stop()
            self.say("Talk soon.")
            await self._until_quiet()
            self.rest()
            return
        if asked and says(NO, words):
            self._resume()
            await self.relay.decide("no")
            return
        if asked and says(YES, words):
            # Anyone in the room can say yes, and speech is misheard. Approval stays a click.
            self._resume()
            self.say("Please confirm that one on screen.")
            return
        if self.held and (says(GO_ON, words) or says(BACKCHANNEL, words)):
            self.held = False
            self._resume()
            return
        if busy and says(HOLD, words):
            if self.mouth:
                self.mouth.pause()
            self.held = True
            self._show_state()
            return
        if busy and not typed and says(BACKCHANNEL, words):
            self._resume()
            return
        self.held = False
        if says(LEAVE, words) and self.group:
            self.group = False
            self.overheard.clear()
            await self._reply("Okay, back to just us.")
            return
        if says(JOIN, words):
            self.group = True
            await self._reply("Happy to. I'll listen, and answer when someone says my name.")
            return
        if self.streaming and says(STATUS, words) and not asked:
            self._resume()
            self.say(f"Still on it. {self.step}." if self.step else "Still here, just thinking.")
            return
        if self.streaming and self.working:
            if self.mouth:
                self.mouth.drop()
            await self._steer(words)
            return
        if self.streaming and not (self.mouth and self.mouth.heard()):
            # Nothing was answered yet, so this is the rest of the same thought.
            await self._drop_turn()
            words = f"{self.prompt} {words}"
        elif busy:
            await self._interrupt()
        self._start(words)

    async def _steer(self, text: str) -> None:
        self.relay.approval = ""
        if self.relay.task_id:
            await self.relay._post(f"/tasks/{self.relay.task_id}/steer", {"text": text})
        else:
            self.relay.queued.append(text)
        self.emit("steered", text=text)
        self.say("Okay.")

    async def _reply(self, text: str) -> None:
        if self.streaming or (self.mouth and self.mouth.busy):
            await self.stop()
        self.emit("reply", text=text)
        self.say(text)
        self._background(self._settle())

    async def stop(self) -> None:
        """Stop talking and working, and keep what was heard for the next turn."""
        self.held = False
        if self.streaming and self.working and self.relay and self.relay.task_id:
            if self.mouth:
                self.mouth.drop()
            self.relay.approval = ""
            await self.relay._post(f"/tasks/{self.relay.task_id}/stop", {})
            with suppress(TimeoutError):
                # The server lists what already ran before it closes the task.
                await asyncio.wait_for(asyncio.shield(self.turn), 5)
        await self._interrupt()
        self._listening()

    async def _interrupt(self) -> None:
        heard = self.mouth.heard() if self.mouth else ""
        if self.prompt and (self.streaming or (self.mouth and self.mouth.busy)):
            self.cut = {"prompt": self.prompt, "heard": heard[:4000]}
        await self._drop_turn()

    async def _drop_turn(self) -> None:
        if self.mouth:
            self.mouth.drop()
        if self.turn and not self.turn.done():
            self.turn.cancel()
            await asyncio.gather(self.turn, return_exceptions=True)
        # A turn cancelled before it began never reaches its own cleanup.
        self.streaming = self.working = False
        self.relay = None

    # --- Answering

    def _start(self, prompt: str, *, ask_host: bool = True) -> None:
        self.prompt, self.step = prompt, ""
        self.working, self.streaming = False, True
        if self.mouth:
            self.mouth.new_turn()
        self.turn = asyncio.create_task(self._answer(prompt, ask_host))

    async def _answer(self, prompt: str, ask_host: bool) -> None:
        try:
            self.number += 1
            self.emit("turn", id=self.number, text=prompt)
            if self.host and ask_host and await self._host_answered(self.number):
                return
            self.emit("thinking")
            await self._stream(prompt)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.emit("turn_error", text=str(error)[:400] or type(error).__name__)
            self.say("Sorry, that didn't work.")
        finally:
            self.streaming = self.working = False
            self.relay = None
        await self._settle()

    async def _settle(self) -> None:
        await self._until_quiet()
        self.touched = self.clock()
        if not self.streaming:
            self._listening()

    async def _until_quiet(self) -> None:
        if self.mouth:
            await self.mouth.quiet.wait()

    async def _host_answered(self, number: int) -> bool:
        """The desktop opens apps and tells the time by itself, without the model."""
        verdict = self.verdicts[number] = asyncio.get_running_loop().create_future()
        try:
            answer = await asyncio.wait_for(verdict, HOST_SECONDS)
        except TimeoutError:
            return False
        finally:
            self.verdicts.pop(number, None)
        if not answer.get("handled"):
            return False
        if isinstance(answer.get("say"), str):
            self.emit("reply", text=answer["say"])
            self.say(answer["say"])
        self.prompt = ""
        self.streaming = False
        await self._settle()
        return True

    async def _stream(self, prompt: str) -> None:
        relay = self.relay = self.new_relay(self.client, AGENT)
        payload = {**self.request, "goal": prompt, "conversational": True}
        if self.cut:
            payload["interrupted"], self.cut = self.cut, None
        if self.overheard:
            payload["overheard"] = list(self.overheard)
            self.overheard.clear()
        speech = voice.SpeechBuffer(first_chunk_chars=38)
        spoke = False
        answer, event, finished = [], "", False
        async with self.client.stream("POST", AGENT, json=payload) as response:
            if response.is_error:
                await response.aread()
                raise RuntimeError(f"LocalMind returned HTTP {response.status_code}: {response.text[:300]}")
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                    continue
                if not line.startswith("data: ") or line[6:] == "[DONE]":
                    continue
                item = json.loads(line[6:])
                if event == "token":
                    answer.append(item["text"])
                    self.emit("token", text=item["text"])
                    if not item.get("silent"):
                        for sentence in speech.feed(item["text"]):
                            spoke = True
                            self.say(sentence)
                elif event == "task":
                    await relay.started(item["id"])
                elif event == "approval":
                    self.working = True
                    self.emit("approval", **item)
                    await relay.asked(item["id"])
                    self.say(f"I need your approval. {item['summary']}?")
                elif event == "tool":
                    self.working = True
                    self.step = item["detail"]
                    self.emit("tool", status=item["status"], detail=item["detail"])
                    if not spoke and not (self.mouth and self.mouth.busy):
                        # A short word beats silence while the next step is worked out.
                        self.say(_FILLERS[self.number % len(_FILLERS)])
                    spoke = True
                elif event == "pointer":
                    self.emit("pointer", **item)
                elif event == "meta":
                    self.request["session_id"] = item.get("session_id") or self.request["session_id"]
                    self.emit("model", name=item.get("model"))
                elif event == "error":
                    raise RuntimeError(item.get("error") or "LocalMind could not reply.")
                elif event == "done":
                    finished = True
                    break
        if not finished:
            raise RuntimeError("LocalMind closed the stream before finishing the reply.")
        for sentence in speech.feed("", final=True):
            self.say(sentence)
        self.emit("reply", text="".join(answer))

    # --- Controls from the desktop

    async def control(self, message: dict[str, Any]) -> None:
        self.touched = self.clock()
        if isinstance(message.get("steer"), str) and message["steer"].strip():
            await self.heard(message["steer"][:2000], typed=True)
        elif message.get("interrupt"):
            await self.stop()
        elif isinstance(message.get("say"), str) and "turn" not in message:
            self.say(message["say"])
        elif isinstance(message.get("session"), str) and message["session"]:
            if message["session"] != self.request.get("session_id"):
                self.request["session_id"], self.cut = message["session"], None
        elif isinstance(message.get("turn"), int):
            verdict = self.verdicts.get(message["turn"])
            if verdict and not verdict.done():
                verdict.set_result(message)
        elif self.relay and self.relay.approval and message.get("id") == self.relay.approval:
            decision = message.get("decision")
            await self.relay.decide(decision if decision in ("yes", "all") else "no")

    def _background(self, work: Any) -> None:
        job = asyncio.create_task(work)
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    def expired(self) -> bool:
        if self.asleep or self.streaming or self.held or (self.mouth and self.mouth.busy):
            return False
        return self.clock() - self.touched > (GROUP_IDLE_SECONDS if self.group else IDLE_SECONDS)

    async def close(self) -> None:
        if self.relay and self.relay.task_id and self.working:
            with suppress(Exception):
                await self.relay._post(f"/tasks/{self.relay.task_id}/stop", {})
        await self._drop_turn()
        for job in tuple(self.jobs):
            job.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)


# --- Real audio -------------------------------------------------------------

async def _microphone(source: str | None) -> AsyncIterator[bytes]:
    process = await asyncio.create_subprocess_exec(
        "pw-record", "--raw", f"--rate={RATE}", "--channels=1", "--format=s16", "--latency=20ms",
        *([f"--target={source}"] if source else []), "-",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        while True:
            try:
                yield await asyncio.wait_for(process.stdout.readexactly(FRAME * 2), 3)
            except (asyncio.IncompleteReadError, TimeoutError) as error:
                raise RuntimeError("The microphone stopped. Check the selected input.") from error
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        await process.stdout.read()
        await process.wait()


def _speech_finder() -> Callable[[bytes, bool], tuple[int, int] | None]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    def options(threshold: float) -> Any:
        return VadOptions(threshold=threshold, min_speech_duration_ms=120, min_silence_duration_ms=250, speech_pad_ms=0)

    quiet, talking = options(0.4), options(0.6)

    def find(pcm: bytes, over_speech: bool) -> tuple[int, int] | None:
        found = get_speech_timestamps(voice.pcm_samples(pcm, normalize=True), vad_options=talking if over_speech else quiet)
        return (found[0]["start"], found[-1]["end"]) if found else None

    return find


async def _routes() -> tuple[str | None, str | None]:
    """Prefer the echo-cancelled microphone, so people can talk over the reply."""
    if os.environ.get("LOCALMIND_MIC_TARGET"):
        return await voice.speech_routes()
    os.environ["LOCALMIND_MIC_TARGET"] = "graphite.clean_mic"
    try:
        source, sink = await voice.speech_routes()
    finally:
        del os.environ["LOCALMIND_MIC_TARGET"]
    return (source, sink) if sink else (None, None)


def _only_one() -> Any:
    """Two conversations would hear and answer each other."""
    path = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / f"localmind-talk-{os.getuid()}.lock"
    lock = open(path, "a")  # noqa: SIM115 - held until the conversation ends
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise RuntimeError("Jarvis is already listening in another window.") from None
    return lock


async def converse(request: dict[str, Any], emit: Callable[..., None], *, first: str = "", speak: bool = True,
                   host: bool = False, stay: bool = False, greeting: str = "") -> None:
    import httpx

    from scripts import jarvis_cli

    loop, task = asyncio.get_running_loop(), asyncio.current_task()
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    source, sink = await _routes()
    # Loading starts now, so the first reply and the second turn find it ready.
    whisper = asyncio.create_task(asyncio.to_thread(voice.load_whisper, desktop=True))
    lock = asyncio.Lock()

    async def transcribe(pcm: bytes) -> str:
        model = await asyncio.shield(whisper)
        async with lock:
            return await asyncio.to_thread(voice.transcribe_pcm, model, pcm, normalize=True, desktop=True)

    with tempfile.TemporaryDirectory(prefix="localmind-talk-", dir=os.environ.get("XDG_RUNTIME_DIR")) as folder:
        worker = mouth = None
        if speak:
            worker = await asyncio.create_subprocess_exec(
                sys.executable, voice.__file__, "synthesize-stream", str(voice.desktop_voice_model()), voice.voice_style(),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True)

            async def synthesize(text: str, audio: Path) -> None:
                worker.stdin.write(json.dumps({"text": text, "path": str(audio)}).encode() + b"\n")
                async with asyncio.timeout(35):
                    await worker.stdin.drain()
                    if await worker.stdout.readline() != b"ready\n":
                        raise RuntimeError("The local speech model did not produce audio.")

            async def play(audio: Path) -> None:
                await voice._run("pw-play", *([f"--target={sink}"] if sink else []), str(audio), timeout=150)

            def audible(levels: list[float]) -> None:
                emit("speaking")
                emit("speech_audio", rate=voice.LEVEL_RATE, levels=levels)

            mouth = Mouth(synthesize, play, Path(folder), audible)
        tasks: list[asyncio.Task[Any]] = []
        talk = None
        try:
            async with httpx.AsyncClient(base_url=jarvis_cli.API, timeout=httpx.Timeout(300, connect=5),
                                         trust_env=False) as client:
                talk = Conversation(client, mouth, emit, request, host=host, stay=stay, duplex=sink is not None)
                turns: asyncio.Queue[str] = asyncio.Queue()
                ear = Ear(transcribe, await asyncio.to_thread(_speech_finder), on_start=talk.speech_started,
                          on_turn=turns.put_nowait, talking=lambda: talk.talking)

                async def answer_turns() -> None:
                    while True:
                        await talk.heard(await turns.get())

                async def controls() -> None:
                    lines = await jarvis_cli.approval_answers()
                    while lines and (line := await lines.readline()):
                        try:
                            message = json.loads(line)
                        except ValueError:
                            message = {"steer": line.decode(errors="replace")} if sys.stdin.isatty() else {}
                        if isinstance(message, dict):
                            await talk.control(message)
                    # Whoever started the conversation is gone, so don't keep the microphone open.
                    talk.ended.set()

                async def clock() -> None:
                    while not talk.ended.is_set():
                        await asyncio.sleep(1)
                        if talk.expired():
                            talk.rest()

                works = [ear.listen(_microphone(source)), answer_turns(), controls(), clock(), talk.ended.wait()]
                if mouth:
                    works.append(mouth.run())
                tasks = [asyncio.create_task(work) for work in works]
                if first:
                    talk._start(first, ask_host=False)
                else:
                    if greeting:
                        talk.say(greeting)
                    emit("listening", group=False)
                waiting = set(tasks)
                while not talk.ended.is_set() and waiting:
                    done, waiting = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
                    for item in done:
                        item.result()
                await talk.close()
        finally:
            for item in tasks:
                item.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if talk:
                await talk.close()
            whisper.cancel()
            await asyncio.gather(whisper, return_exceptions=True)
            if worker:
                if worker.returncode is None:
                    with suppress(ProcessLookupError):
                        worker.kill()
                await worker.wait()


def greeting() -> str:
    hour = time.localtime().tm_hour
    part = "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 17 else "Good evening"
    return f"{part}. I'm listening."


def main(args: list[str]) -> int:
    from scripts import jarvis_cli

    parser = argparse.ArgumentParser(prog="@jarvis talk", description="Have a live spoken conversation")
    parser.add_argument("--model", default="general")
    parser.add_argument("--mute", action="store_true", help="show replies without speaking them")
    parser.add_argument("--stream-json", action="store_true", help="print events as JSON lines")
    parser.add_argument("--host", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--stay", action="store_true", help="wait for the name again instead of ending when it goes quiet")
    parser.add_argument("--greet", action="store_true", help="say hello first")
    parser.add_argument("--session", help=argparse.SUPPRESS)
    parser.add_argument("first", nargs="*", help="what to say first")
    options = parser.parse_args(args)
    required = ("microphone", "transcription", *(() if options.mute else ("playback", "speech")))
    checks = voice.readiness()
    if missing := [name for name in required if not checks[name]]:
        raise RuntimeError(f"Unavailable: {', '.join(missing)}. Run @jarvis voice setup and check PipeWire.")
    session = options.session or jarvis_cli.saved_session()
    if not session:
        session = str(uuid.uuid4())
        jarvis_cli.set_session(session)

    def emit(event: str, **fields: Any) -> None:
        if options.stream_json:
            print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)
        elif event == "turn":
            print(f"\nYou: {fields['text']}\nJarvis: ", end="", flush=True)
        elif event == "token" or event == "reply" and not fields.get("streamed"):
            if event == "token":
                emit.streamed = True
                print(fields["text"], end="", flush=True)
            elif not emit.streamed:
                print(fields["text"], flush=True)
            else:
                emit.streamed = False
                print(flush=True)
        elif event == "approval":
            print(f"\nNeeds your OK: {fields['summary']}\nType: "
                  f"{json.dumps({'id': fields['id'], 'decision': 'yes'})}", flush=True)
        elif event == "turn_error":
            print(f"\n{fields['text']}", flush=True)

    emit.streamed = False
    lock = None
    try:
        lock = _only_one()
        asyncio.run(converse({"session_id": session, "workspace_path": str(Path.cwd()), "chat_model": options.model},
                             emit, first=" ".join(options.first), speak=not options.mute, host=options.host,
                             stay=options.stay, greeting=greeting() if options.greet else ""))
    except (asyncio.CancelledError, KeyboardInterrupt):
        return 130
    except (OSError, RuntimeError, ValueError) as error:
        if not options.stream_json:
            raise
        emit("error", text=str(error))
        return 1
    finally:
        if lock:
            lock.close()
    emit("ended")
    return 0
