import asyncio
import json
import wave
from types import SimpleNamespace

import httpx
import pytest

from backend.jarvis import autopilot
from backend.tests.test_jarvis_autopilot import home, model, server_events  # noqa: F401
from scripts import jarvis_converse as talk
from scripts import jarvis_voice

pytestmark = pytest.mark.asyncio


class Backend:
    """Streams scripted replies. A step may be an asyncio.Event to wait on."""

    def __init__(self, *replies):
        self.replies, self.asked, self.posts = list(replies), [], []

    async def __call__(self, request):
        body = json.loads(request.content)
        if request.url.path != talk.AGENT:
            self.posts.append((request.url.path.removeprefix(talk.AGENT), body))
            return httpx.Response(200, json={})
        self.asked.append(body)
        steps = self.replies.pop(0)

        async def stream():
            for step in steps:
                if isinstance(step, asyncio.Event):
                    await step.wait()
                else:
                    yield server_events(step).encode()

        return httpx.Response(200, content=stream())


META, DONE = ("meta", {"session_id": "s", "model": "m"}), ("done", {})
TASK = ("task", {"id": "t1"})


def reply(*parts):
    return [META, TASK, *(("token", {"text": part}) for part in parts), DONE]


async def until(check):
    async with asyncio.timeout(3):
        while not check():
            await asyncio.sleep(0.005)


class Room:
    """A conversation with a silent speaker whose clips last until told otherwise."""

    def __init__(self, tmp_path, *replies, seconds=0.0, **options):
        self.backend, self.events, self.played, self.seconds = Backend(*replies), [], [], seconds
        self.options, self.folder = options, tmp_path

    async def __aenter__(self):
        async def synthesize(text, audio):
            with wave.open(str(audio), "wb") as output:
                output.setparams((1, 2, 1000, 0, "NONE", ""))
                output.writeframes(bytes(2 * max(1, int(self.seconds * 1000))))
            self.last = text

        async def play(audio):
            with wave.open(str(audio)) as clip:
                length = clip.getnframes() / clip.getframerate()
            self.played.append(length)
            await asyncio.sleep(length)

        self.mouth = talk.Mouth(synthesize, play, self.folder, lambda levels: self.emit("speaking"))
        self.client = httpx.AsyncClient(base_url="http://localhost", transport=httpx.MockTransport(self.backend))
        self.talk = talk.Conversation(self.client, self.mouth, self.emit, {"session_id": "s"}, **self.options)
        self.running = asyncio.create_task(self.mouth.run())
        return self

    async def __aexit__(self, *_):
        await self.talk.close()
        self.running.cancel()
        await asyncio.gather(self.running, return_exceptions=True)
        await self.client.aclose()

    def emit(self, event, **fields):
        self.events.append((event, fields))

    def names(self):
        return [name for name, _ in self.events]

    async def hear(self, text):
        self.talk.speech_started()
        await asyncio.sleep(0.01)
        await self.talk.heard(text)

    async def finish(self):
        await until(lambda: self.names()[-1:] == ["listening"] and not self.talk.streaming)


async def test_turns_flow_without_the_wake_word(tmp_path):
    async with Room(tmp_path, reply("Hello there. "), reply("Quite well. ")) as room:
        await room.hear("Jarvis, hi!")
        await room.finish()
        await room.hear("How are you?")
        await room.finish()
        assert [item["goal"] for item in room.backend.asked] == ["hi!", "How are you?"]
        assert room.mouth.recent == talk.deque(["Hello there.", "Quite well."])


async def test_cutting_in_stops_speech_and_remembers_what_was_heard(tmp_path):
    async with Room(tmp_path, reply("One two three four five six seven eight nine ten. "), reply("Sure. "), seconds=1) as room:
        await room.hear("Tell me a story")
        await until(lambda: room.played)
        await asyncio.sleep(0.45)
        room.talk.speech_started()
        await asyncio.sleep(0.01)
        assert room.mouth.paused
        await room.talk.heard("Make it about dragons")
        await until(lambda: len(room.backend.asked) == 2)
        cut = room.backend.asked[1]["interrupted"]
        assert cut["prompt"] == "Tell me a story"
        assert cut["heard"].startswith("One") and "nine" not in cut["heard"]


@pytest.mark.parametrize("noise", ["", "Mm-hmm.", "uh-huh", "Yeah, right.", "you"])
async def test_nods_and_noise_resume_the_sentence(tmp_path, noise):
    async with Room(tmp_path, reply("A long sentence to say. "), seconds=0.6) as room:
        await room.hear("Tell me")
        await until(lambda: room.played)
        await asyncio.sleep(0.4)
        await room.hear(noise)
        await room.finish()
        assert len(room.backend.asked) == 1 and len(room.played) == 2 and room.played[1] < 0.6
        assert room.mouth.said == ["A long sentence to say."]


async def test_own_voice_is_not_a_turn(tmp_path):
    async with Room(tmp_path, reply("The weather is lovely in Chennai today. "), seconds=0.3) as room:
        await room.hear("Tell me")
        await until(lambda: room.played)
        await room.hear("weather is lovely in Chennai")
        await room.finish()
        assert len(room.backend.asked) == 1


async def test_adding_to_a_thought_before_the_answer_joins_it(tmp_path):
    waiting = asyncio.Event()
    async with Room(tmp_path, [META, TASK, waiting], reply("Hot. ")) as room:
        await room.hear("What's the weather like")
        await until(lambda: room.backend.asked)
        await room.hear("in Chennai in May?")
        await room.finish()
        assert room.backend.asked[1]["goal"] == "What's the weather like in Chennai in May?"
        assert "interrupted" not in room.backend.asked[1]


async def test_talking_during_a_task_steers_it_and_status_does_not(tmp_path):
    waiting = asyncio.Event()
    tool = ("tool", {"name": "move", "status": "completed", "detail": "Moved 3 files"})
    async with Room(tmp_path, [META, TASK, tool, waiting, *reply("All sorted. ")[2:]]) as room:
        await room.hear("Sort my downloads")
        await until(lambda: room.talk.working)
        await room.hear("How's it going?")
        await until(lambda: any("Moved 3 files" in text for text in room.mouth.recent))
        assert room.backend.posts == []
        await room.hear("Only the PDFs")
        assert room.backend.posts == [("/tasks/t1/steer", {"text": "Only the PDFs"})]
        waiting.set()
        await room.finish()
        assert len(room.backend.asked) == 1


async def test_a_spoken_yes_never_approves_but_no_declines(tmp_path):
    waiting = asyncio.Event()
    asking = ("approval", {"id": "a1", "summary": "Move 3 files"})
    async with Room(tmp_path, [META, TASK, asking, waiting, *reply("Left them. ")[2:]]) as room:
        await room.hear("Sort my downloads")
        await until(lambda: room.talk.relay and room.talk.relay.approval)
        for yes in ("Yes.", "Yeah, go ahead", "do it"):
            await room.hear(yes)
        assert not [post for post in room.backend.posts if "approvals" in post[0]]
        await room.hear("No.")
        assert room.backend.posts[-1] == ("/approvals/a1", {"decision": "no"})
        waiting.set()
        await room.finish()


async def test_a_click_approves(tmp_path):
    asking = ("approval", {"id": "a1", "summary": "Move 3 files"})
    async with Room(tmp_path, [META, TASK, asking, asyncio.Event()]) as room:
        await room.hear("Sort my downloads")
        await until(lambda: room.talk.relay and room.talk.relay.approval)
        await room.talk.control({"id": "old", "decision": "yes"})
        assert room.backend.posts == []
        await room.talk.control({"id": "a1", "decision": "yes"})
        assert room.backend.posts == [("/approvals/a1", {"decision": "yes"})]


async def test_hold_on_waits_until_told_to_go_on(tmp_path):
    async with Room(tmp_path, reply("A long sentence to say. "), seconds=0.4) as room:
        await room.hear("Tell me")
        await until(lambda: room.played)
        await room.hear("Hold on a second")
        await room.hear("Hold on.")
        await asyncio.sleep(0.5)
        assert room.mouth.busy and room.mouth.paused and not room.talk.expired()
        await room.hear("Okay, go on")
        await room.finish()
        assert room.mouth.said == ["A long sentence to say."] and len(room.backend.asked) == 1


async def test_stop_ends_speech_and_the_running_task(tmp_path):
    waiting = asyncio.Event()
    tool = ("tool", {"name": "move", "status": "completed", "detail": "Moved 3 files"})
    async with Room(tmp_path, [META, TASK, tool, waiting, DONE]) as room:
        await room.hear("Sort my downloads")
        await until(lambda: room.talk.working)
        asyncio.get_running_loop().call_later(0.05, waiting.set)
        await room.hear("Jarvis, stop")
        assert room.backend.posts == [("/tasks/t1/stop", {})]
        assert not room.talk.streaming and room.names()[-1] == "listening"


async def test_group_mode_listens_and_answers_only_by_name(tmp_path):
    async with Room(tmp_path, reply("Pizza, obviously. ")) as room:
        await room.hear("Jarvis, join us")
        await room.finish()
        await room.hear("I think we should get pizza tonight")
        await room.hear("No way, let's have dosa")
        assert room.backend.asked == []
        await room.hear("What do you think, Jarvis?")
        await room.finish()
        assert room.backend.asked[0]["overheard"] == ["I think we should get pizza tonight", "No way, let's have dosa"]
        await room.hear("Jarvis, leave us")
        await room.finish()
        assert not room.talk.group and not room.talk.overheard


async def test_without_echo_cancelling_only_its_name_or_stop_cuts_in(tmp_path):
    async with Room(tmp_path, reply("A long sentence to say. "), reply("Yes? "), seconds=0.5, duplex=False) as room:
        await room.hear("Tell me")
        await until(lambda: room.played)
        await room.hear("something from the television")
        assert not room.mouth.paused and len(room.backend.asked) == 1
        await room.hear("Jarvis, another one")
        await until(lambda: len(room.backend.asked) == 2)


async def test_desktop_can_answer_a_turn_itself(tmp_path):
    async with Room(tmp_path, host=True) as room:
        await room.talk.heard("Open Firefox")
        await until(lambda: room.talk.verdicts)
        await room.talk.control({"turn": 1, "handled": True, "say": "Opening Firefox."})
        await room.finish()
        assert room.backend.asked == [] and room.mouth.said == ["Opening Firefox."]


async def test_goodbye_and_silence_end_the_conversation(tmp_path):
    now = [0.0]
    async with Room(tmp_path, clock=lambda: now[0]) as room:
        now[0] = talk.IDLE_SECONDS + 1
        assert room.talk.expired()
        room.talk.group = True
        assert not room.talk.expired()
        await room.hear("Jarvis, that's all, thanks")
        assert room.talk.ended.is_set()


async def test_failed_turn_keeps_the_conversation_open(tmp_path):
    async with Room(tmp_path, [META, ("error", {"error": "No model"})], reply("Back. ")) as room:
        await room.hear("Hello")
        await room.finish()
        assert ("turn_error", {"text": "No model"}) in room.events
        await room.hear("Hello again")
        await room.finish()
        assert room.mouth.said == ["Back."]


async def listen(script, *, talking=False, transcript=lambda pcm: "Hello."):
    """Run the ear over 50 ms frames, where 1 is speech and 0 is quiet."""
    starts, turns, calls = [], [], []

    async def frames():
        for value in script:
            yield (b"\x01\x00" if value == "1" else b"\x00\x00") * talk.FRAME
            await asyncio.sleep(0)

    def find(pcm, _talking):
        first, last = pcm.find(b"\x01"), pcm.rfind(b"\x01")
        return None if first < 0 else (first // 2, last // 2 + 1)

    async def transcribe(pcm):
        calls.append(len(pcm))
        return transcript(pcm)

    await talk.Ear(transcribe, find, on_start=lambda: starts.append(1), on_turn=turns.append,
                   talking=lambda: talking).listen(frames())
    return starts, turns, calls


async def test_ear_splits_turns_and_starts_early_in_the_pause():
    starts, turns, _ = await listen("0" * 8 + "1" * 20 + "0" * 20 + "1" * 20 + "0" * 20)
    assert len(starts) == 2 and turns == ["Hello.", "Hello."]


async def test_ear_waits_through_a_pause_in_an_unfinished_sentence():
    texts = iter(["I want to go to", "I want to go to Madurai."])
    _, turns, calls = await listen("1" * 20 + "0" * 16 + "1" * 20 + "0" * 20, transcript=lambda _: next(texts))
    assert turns == ["I want to go to Madurai."] and calls[1] > calls[0]


async def test_ear_needs_more_than_a_click_to_interrupt_speech():
    assert (await listen("0" * 8 + "1" * 4 + "0" * 40, talking=True))[0] == []
    assert (await listen("0" * 8 + "1" * 4 + "0" * 40))[0] == [1]


async def test_phrases_mean_what_people_mean_by_them():
    assert talk.pause_needed("So I was thinking and") > talk.pause_needed("What about you") > talk.pause_needed("Done.")
    for text in ("stop", "Never mind.", "okay stop", "Stop it, please"):
        assert talk.says(talk.STOP, text), text
    for text in ("Stop the music in Firefox", "wait times at the clinic", "yes but do it later", "right click the icon"):
        assert not any(talk.says(rule, text) for rule in (talk.STOP, talk.HOLD, talk.BACKCHANNEL, talk.YES)), text
    assert not talk.is_echo("what about tomorrow", "The weather is lovely in Chennai today.")


async def test_server_keeps_only_what_was_heard(home, model):  # noqa: F811
    from backend import main

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://localhost") as client:
        async def ask(**fields):
            async with asyncio.timeout(5):
                return await client.post(talk.AGENT, json={"session_id": "talk-1", "conversational": True, **fields})

        model.turns += ["A very long story about a brave knight.", "Dragons it is.", "Dosa."]
        await ask(goal="Tell me a story")
        await ask(goal="Dragons please", interrupted={"prompt": "Tell me a story", "heard": "A very long"})
        history = [(item["role"], item["content"]) for item in model.prompts[-1]["messages"][1:]]
        assert history == [("user", "Tell me a story"), ("assistant", "A very long … [interrupted here]"),
                           ("user", "Dragons please")]
        await ask(goal="And you?", interrupted={"prompt": "Never saved", "heard": ""}, overheard=["Pizza or dosa"])
        messages = model.prompts[-1]["messages"]
        assert messages[-2]["content"] == "[interrupted before answering]"
        assert "- Pizza or dosa" in messages[-1]["content"] and messages[-1]["content"].endswith("says to you: And you?")
        saved = [item["content"] for item in main._session_messages("talk-1")]
        assert saved[-2:] == ["And you?", "Dosa."] and not any("Pizza" in item for item in saved)
    assert autopilot.running._tasks == {}




@pytest.mark.parametrize(("score", "seconds", "expected"), [(-0.2, 1, "Hello."), (-2.0, 1, ""), (-2.0, 4, None)])
async def test_short_transcripts_drop_hums_and_recheck_unclear_speech(monkeypatch, score, seconds, expected):
    np = pytest.importorskip("numpy")
    tokenizer = pytest.importorskip("faster_whisper.tokenizer")
    seen = []
    monkeypatch.setattr(tokenizer, "Tokenizer", lambda *_args, **_kwargs: SimpleNamespace(decode=lambda _: " Hello."))
    whisper = SimpleNamespace(
        feature_extractor=lambda _: np.zeros((80, 3000)), hf_tokenizer=None, get_prompt=lambda *_args, **_kwargs: [1],
        encode=lambda features: seen.append(features.shape[1]),
        model=SimpleNamespace(is_multilingual=True, generate=lambda *_args, **_kwargs: [
            SimpleNamespace(scores=[score], sequences_ids=[[1]])]))
    samples = np.zeros(seconds * jarvis_voice.SAMPLE_RATE)
    assert jarvis_voice.transcribe_short(whisper, samples) == expected
    assert seen == [800]
    monkeypatch.setenv("LOCALMIND_VOICE_LANGUAGE", "auto")
    assert jarvis_voice.transcribe_short(whisper, samples) is None


async def test_staying_conversation_dozes_until_it_hears_its_name(tmp_path):
    now = [0.0]
    async with Room(tmp_path, reply("Morning. "), stay=True, clock=lambda: now[0]) as room:
        now[0] = talk.IDLE_SECONDS + 1
        assert room.talk.expired()
        room.talk.rest()
        assert room.names()[-1] == "asleep" and not room.talk.ended.is_set() and not room.talk.expired()
        await room.hear("Did you see the match last night?")
        assert room.backend.asked == [] and room.names()[-1] == "asleep"
        await room.hear("Jarvis, good morning")
        await room.finish()
        assert [item["goal"] for item in room.backend.asked] == ["good morning"]
        await room.hear("That's all")
        await until(lambda: room.names()[-1] == "asleep")
        assert not room.talk.ended.is_set()


async def test_only_one_conversation_listens_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    first = talk._only_one()
    with pytest.raises(RuntimeError, match="already listening"):
        talk._only_one()
    first.close()
    talk._only_one().close()
