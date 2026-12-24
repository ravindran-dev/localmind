# JARVIS task agent

The task agent works on files, apps and windows step by step with the local
Qwen 4B model. It picks one tool, sees the result, and continues until the task
is done, for up to 24 steps.

## Use it

| Terminal | TUI | What it does |
|---|---|---|
| `@jarvis do "sort my downloads by type"` | `/do TASK` | Work on a task |
| `@jarvis do --trust "..."` | | Skip approval for file changes that can be undone |
| `@jarvis undo` | `/undo` | Reverse the last task's file changes |
| `@jarvis routine save NAME` | `/routine save NAME` | Keep the last finished task |
| `@jarvis routine run NAME` | `/routine run NAME` | Replay it without loading a model |

Direct requests such as "open firefox" or "find my resume pdf" also start it.

## How it fits together

- `backend/jarvis/agent_intent.py` spots requests that need action.
- `backend/jarvis/autopilot.py` runs the loop, approvals and replay.
- `backend/jarvis/agent_tools.py` holds the file, app and system tools and their path rules.
- `backend/jarvis/screen.py` holds the six tools that use other apps, and their safety rules.
- `scripts/jarvis_screen.py` reads and presses controls through AT-SPI. It runs under
  `/usr/bin/python3`, which has the GObject bindings.
- `backend/jarvis/routines.py` stores finished tasks, undo records and routines.
- `backend/jarvis/agent_api.py` serves `/api/jarvis/agent`.
- `scripts/jarvis_agent.py` is the terminal client.

The loop makes up for what a 4B model lacks. It corrects repeated calls, stops
after four failures in a row, shortens old results to fit the 8K context, and
shows the model a similar earlier task that worked. Code writes the "What ran"
list, so it reports real actions even if the model's summary is wrong.

One model runs the whole task, because loading another one takes much longer
than a step. Thinking is off: in a ten-prompt check on 2026-12-24, Qwen 4B chose
the right tool every time with and without thinking, and took half as long without.

## What it asks about

- **Runs directly:** finding, listing and reading ordinary files in your home
  folder, creating a new file, opening apps, switching windows, system checks,
  and metadata commands such as `ls` and `df`.
- **Asks first:** moving, copying, editing or replacing files, Trash, other
  commands, closing windows, saving notes, hidden files, paths outside your home
  folder, and web addresses once it has read private text.
- **Refuses:** changes outside your home folder, credentials and key files, sudo,
  shells, and overwriting a file by moving another one onto it.

`all` and `--trust` only cover file changes that `/undo` can reverse. Restore
trashed files from Trash.

## Using other apps

`read_app` lists an app's controls as numbered text through Linux accessibility.
`click` and `type_text` use those numbers and return the new screen. `press_keys`
sends a shortcut, `point_at` highlights a control without pressing it, and `look`
shows a screenshot to the same Qwen model. Numbered text is quicker and more
reliable for a 4B model than guessing pixel positions. In a test page in Firefox on
2026-12-24, each action took about half a second, excluding the model's own time.

- **Permission:** it asks once per app per task. It asks again before pressing
  anything named like send, buy, delete, save or allow, any button without a name,
  and Enter outside a search box. This goes by the control's name, so a harmful
  button with a harmless name would not be caught.
- **Never:** password fields, terminals, password managers, permission dialogs, or
  anything while the screen is locked.
- **Stop:** press Esc twice within a second. This needs read access to `/dev/input`
  (the `input` group). Only Esc and mouse activity are examined, and nothing is stored.
- **Your mouse:** most presses go straight to the app. When the pointer or keyboard
  is needed, it waits until you stop using the mouse.
- **Correct it:** `POST /api/jarvis/agent/tasks/{id}/steer` with `{"text": "..."}`, or
  write `{"steer": "..."}` to the stdin of `ask --stream-json --agent`. A correction
  also declines a waiting action. `POST .../tasks/{id}/stop` stops the task.
- **Privacy:** screenshots stay in memory and go only to the local model.

Kitty and some other apps expose no controls. Chrome and Electron apps may need
`--force-renderer-accessibility`. These tasks can't be saved as routines, because
control numbers change with every screen.

## Live conversation

Talking is the default. `@jarvis` says hello and starts listening as soon as it opens,
and typed messages join the same conversation. After 25 quiet seconds it waits for
"Jarvis". **F7** turns the microphone off or on, and `/voice off` keeps it off for
future launches too. The orb uses the same conversation for spoken requests.

JARVIS listens while it thinks and speaks, and keeps Whisper and Piper loaded between
turns. Only one window can hold a conversation at a time. `scripts/jarvis_converse.py`
holds the rules, and `@jarvis talk` runs it without the app:

| Someone says | While JARVIS is | Result |
|---|---|---|
| Anything new | speaking | Stops within half a second and answers. It remembers only what was heard |
| "mm-hmm", "yeah", or a cough | speaking | Carries on with the sentence |
| The rest of a thought | thinking | Joins both parts into one request |
| "hold on", then "go on" | speaking | Pauses, then resumes |
| A correction | working on a task | Steers the task |
| "how's it going?" | working on a task | Says the latest step, without the model |
| "yes" | waiting for approval | Asks for a click. "No" declines |
| "stop" | speaking or working | Stops both |

- **Groups:** say "Jarvis, join us". It then listens to everyone and answers only when
  someone says its name. The last ten remarks are kept in memory, given to the local
  model when it's asked something, and never saved. "Jarvis, leave us" ends this.
- **Ending:** say "that's all", or stay quiet for 25 seconds (10 minutes in a group). The app
  then waits for "Jarvis"; the orb goes back to its wake word.
- **Voices:** it can't tell people apart, so anyone in the room can give it requests.
- **Echo:** talking over it freely needs the echo-cancelled `graphite.clean_mic`. Without
  that, only its name or "stop" interrupts.
- **Language:** English by default. Set `LOCALMIND_VOICE_LANGUAGE` to a code such as `ta`,
  or to `auto`, which is several times slower.

Phrases are transcribed without Whisper's 30-second padding. On this laptop's CPU in
power-saver mode, that cut Whisper Small from about 4.5 to 0.5 seconds per phrase on
2026-12-24, using synthesized voices.

## Voice and the desktop orb

Dmon's Jarvis orb runs `@jarvis --desktop-lifecycle ask --stream-json --agent`.
That starts a conversational task: prose streams as it is written so speech
can begin early, and the "What ran" list is shown but not read aloud.

The command prints JSON lines. When it prints an `approval` event, write
`{"id": "...", "decision": "yes"}` to its stdin (`yes`, `all` or `no`). A closed
stdin means no. `pointer` events give the screen position to highlight. `speech_audio` events carry the loudness of the clip about to
play, for animation.

Set `LOCALMIND_VOICE_STYLE` to `jarvis` or `ultron` to change the Piper voice.
Undo and routine requests also work in plain words, such as "undo that" and
"run my morning routine". They never load a model.
