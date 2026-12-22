# Sky — an AI agent that controls Windows through a neural network

**README languages:** English | [Русский](README.ru.md)

Sky is an open implementation of the OpenAI Skydive idea for Windows: a vision-capable
neural network looks at screenshots of your screen, decides on its own what to do,
and controls the mouse and keyboard through simple text commands. The program has a
web interface: API key input, a clear timeline of what the agent is doing,
step-by-step screenshots, confirmation requests and detailed logs.

It works through an OpenAI-compatible API, by default **routerai.ru** (`https://routerai.ru/api/v1`).
No heavy dependencies: only Python (standard library) and Pillow.

---

## Quick start

1. Install Python 3.10+ for Windows (tick "Add python.exe to PATH").
2. Run **`start.bat`** or **`start.vbs`** (or `python sky.py`).
   On the first launch `start.bat` installs Pillow automatically if it is missing.
   `start.vbs` starts Sky with no console window flashing at all (double-click).
3. A browser opens with the web interface `http://127.0.0.1:8765/`.
4. Click **"⚙ Settings"**, paste your routerai.ru API key and click "Check key" → "Save".
5. Describe the task in the input box and click **"▶ Start"**.

> **Tip:** first try a task with **Dry-run** enabled — the agent will plan everything
> and show the commands, but won't move the mouse or press keys.

### Command-line options

```
python sky.py [--host 127.0.0.1] [--port 8765] [--no-browser] [--no-hotkeys] [--console] [--no-tray]
```

| Option          | What it does                                                     |
|-----------------|------------------------------------------------------------------|
| `--host`        | web interface address (default `127.0.0.1`, local only)         |
| `--port`        | port (if busy, the next free one is chosen automatically)        |
| `--no-browser`  | don't open the browser automatically                             |
| `--no-hotkeys`  | don't register global hotkeys                                    |
| `--console`     | run in the console and keep it visible (the log stays there)     |
| `--no-tray`     | don't create the tray icon and don't detach into the background  |

---

## Hotkeys

| Action              | Default combo      | Fallbacks if the main one is taken by another program |
|---------------------|--------------------|-------------------------------------------------------|
| Emergency stop      | `F12`              | `Ctrl+Alt+Q`, then `Ctrl+Shift+F12`                   |
| Pause / resume      | `Ctrl+Alt+P`       | `Ctrl+Shift+P`, then `Ctrl+Alt+Pause`                 |

If a combo is already taken by another application (Windows returns error 1409), Sky
automatically takes the next one from the list. The **actual** combos are shown in the
console at startup and in the web interface (the hint next to the Dry-run checkbox and
the tooltip on the status). If none could be registered, you can still control the agent
with the "Stop" and "Pause" buttons in the interface.

---

## Web interface

- **Header** — agent status (`Ready to start` / `Running` / `Waiting for answer` /
  `Paused` / `Stopping…` / `Finished` / `Stopped` / `Error`),
  counters (tokens, cost, actions, time), the current model chip (click — open
  settings) and the "⚙ Settings" button. If no key is set, a banner with a "Paste key"
  button appears under the header.
- **Task box** — the task text, the **Dry-run** checkbox, a hint with the real hotkeys,
  and the "▶ Start / ⏸ Pause / ⏹ Stop" buttons.
- **Voice** — the "🎤 Voice" button turns on continuous microphone listening; below the
  legend a status panel appears (loading the model, download with progress, "listening
  to the microphone", "waiting for a command", error), live recognised speech and
  trigger counters (see the "Voice control" section).
- **Screen** — the latest screenshot exactly as the neural network sees it, with action
  markers of the current turn (click, cursor, drag, scroll, zoom) and a legend. Under
  the screenshot — the active window, cursor position, image size and held keys/mouse
  buttons.
- **What the neural network is doing** — right column:
  - "💭 Model reasoning" — a collapsible block with the reasoning text (if the model
    returns it), updated in real time;
  - "📡 Model response (commands)" — the response stream as it is generated;
  - a question card — when the model calls `ask` or `confirm`, an answer field and
    buttons appear (including "Yes / No" for confirmations); the agent waits without
    an answer;
  - the **timeline** — a clear feed: turns, notes (`note`), messages (`say`), actions
    with results and statuses (`ok`, `dry`, `blocked`, `error`), questions and answers.
- **Detailed logs** — the bottom panel: coloured records by source (system, model,
  agent, action, screen, user, error), category filters (All / Actions / Model /
  Agent / Screen / Execution / User / Errors), search, choosing a past run's log from
  a drop-down list, downloading `.jsonl`, clearing the panel, collapsing the panel
  (the "▾" button). The logs contain: model requests (model, number of messages,
  screenshot size), responses (time, tokens, cost), retries, all commands and their
  results, errors.
- **Settings** — modal window:
  - *Connection*: base URL, API key (a password field with an "👁" button and "Check
    key"; stored locally only, the interface only gets "key is set" and the last 4
    characters);
  - *Model*: the provider's model list with search (price per 1M tokens, context
    length, reasoning / temperature support), the "⟳ Refresh list" button and a field
    for entering an id manually;
  - *Behaviour*: temperature, max turns, commands per turn, pause after actions, max
    screenshot side, JPEG quality, how many past turns to remember, the agent's reply
    language, confirmation for `run`, voicing the agent's messages (`say` / `done`)
    through browser speech synthesis;
  - *Voice control (microphone)*: comma-separated wake words, microphone selection
    (system or a specific device), how many seconds to wait for a command after the
    wake word, auto-start of the task, recognition model status;
  - *Interface language*: "Auto (system language)", English, Русский — and any other
    language that has a file in the `localization\` folder. By default the interface
    is English (or in the browser/system language when "Auto" is selected); after
    changing the language the page reloads.

---

## Voice control (microphone)

Sky can continuously listen to the microphone and wake up on a wake word —
speech is recognised locally, audio is never sent anywhere, the internet is
only needed to download the selected model for the first time.

In the settings ("Voice control") you can choose the **recognition engine** and **model**:

| Engine | Models | Features |
|---|---|---|
| **Vosk** | `vosk-model-small-ru-0.22` (46 MB, fast), `vosk-model-ru-0.42` (1.8 GB, more accurate) | Streaming recognition, very light and fast. Knows only Russian words: "Steam", "Discord" often turn into "стим", "дискорд" etc. |
| **faster-whisper** | `tiny` (75 MB), `base` (145 MB), `small` (480 MB, a good balance for CPU), `medium` (1.5 GB), `large-v3-turbo` (1.6 GB), `large-v3` (3.1 GB) | OpenAI's Whisper in CTranslate2: understands normal speech and English names (Steam, Discord, Telegram). Uses the GPU (CUDA, float16) when cuBLAS/cuDNN are available, otherwise automatically the CPU (int8). The CUDA check runs with a timeout in a separate thread and is remembered for the process: if `cublas64_12.dll` is missing or CUDA hangs, the engine loads on the CPU (int8) right away and doesn't "get stuck" in the loading state. |
| **whisper.cpp** | `ggml-tiny` (74 MB), `ggml-base` (141 MB), `ggml-small` (465 MB, a good balance), `ggml-medium-q5_0` (514 MB), `ggml-large-v3-turbo-q5_0` (547 MB), `ggml-large-v3-q5_0` (1.0 GB) | The same Whisper, but as a separate `whisper-cli.exe` (downloaded automatically, CPU). |
| **TinyASR** (default; from Telegram, `github.com/dkaraush/tinyasr`) | `en-ru-uk` (32 MB, recommended), `en-es-it-pt`, `fr-de`, `tr-az`, `ar`, `en-fa`, `en-km`, `hi-mr-ur`, `id-ms`, `uz`, `zh` (29–36 MB) | A streaming engine in Rust (Zipformer, INT4): built-in Silero VAD, end-of-phrase detection, punctuation and language detection. The model is only ~32 MB, recognises speech as it is spoken (like Vosk), but understands "Steam", "Discord" etc. Runs on the CPU. |

How it works:

- Vosk recognises speech in streaming mode (you see a "partial" phrase as you speak).
  Whisper is not streaming, so speech is cut by pauses (energy VAD): a phrase ends with
  a pause of ~0.9 s, and after the wake word — ~1.6 s (so a command spoken slowly
  isn't split into pieces). Short pauses between words don't accumulate: "скай, введи
  пинкод 2103" is recognised as one phrase. While recognition is in progress, the
  voice panel shows "…".
- Models are downloaded once when the engine is first enabled (with progress in the
  status panel) into `%USERPROFILE%\.sky\models\`:
  - `models\vosk-model-*\` — Vosk;
  - `models\faster-whisper\<model>\` (files `model.bin`, `config.json`, `tokenizer.json`, …);
  - `models\whisper.cpp\bin\Release\whisper-cli.exe` and `models\whisper.cpp\models\ggml-*.bin`;
  - `models\tinyasr\en-ru-uk.tzf.gz` and `models\tinyasr\silero_vad.onnx.gz` (downloaded
    from GitHub with SHA-256 verification against a pinned tinyasr revision).
- TinyASR recognises speech in streaming mode: audio is fed in chunks, the engine finds
  speech itself (Silero VAD), adds punctuation and the end of a phrase; a finished
  phrase (Commit with a period/question mark/exclamation mark) goes to Sky as a whole.
  A recognition session is limited to 5 minutes — Sky recreates it automatically
  earlier (after ~290 s) or on `StreamLimitError`.
- In the model list already downloaded models are marked "✓ loaded". Changing the
  engine or model while voice is on restarts listening.
- By default **TinyASR** (`en-ru-uk`) is used: it is the lightest (32 MB), streaming
  and understands Russian speech and names like "Steam", "Discord" better than the
  others. If the `tinyasr` package is not installed, pick another engine in the
  settings: on a weak CPU — Vosk or `small` / `ggml-small`; on a GPU (if
  cuBLAS/cuDNN are installed) — faster-whisper `large-v3-turbo`; without Python
  libraries — whisper.cpp `ggml-large-v3-turbo-q5_0`.
- faster-whisper needs the `faster-whisper` and `numpy` packages (installed from
  `requirements.txt` / `start.bat`); whisper.cpp additionally only needs `numpy`
  (the `whisper-cli.exe` binary is downloaded by itself).
- GPU for faster-whisper (CUDA): the pip packages `nvidia-cublas-cu12` and
  `nvidia-cudnn-cu12` will do — installing the CUDA Toolkit is not required. Sky
  looks for their DLLs (`cublas64_12.dll` etc.) in
  `site-packages\nvidia\{cublas,cudnn,cuda_nvrtc}\bin` (and in `CUDA_PATH\bin`) and
  adds the found directories to the process `PATH`, so you don't need to add them
  manually. If the DLLs are missing, the engine loads on the CPU (int8) automatically.
- TinyASR: on Windows there is no ready wheel on PyPI, so the `tinyasr` package is
  built from source once (Rust and a C compiler are required). Building with the GNU
  toolchain (no Visual Studio or Windows SDK):
  ```
  rustup toolchain install stable-x86_64-pc-windows-gnu
  pip install maturin
  # from the unpacked tinyasr sdist (bindings/python): GCC (w64devkit) in PATH,
  # PYO3_PYTHON=<path to python.exe>, CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=<path to gcc.exe>
  cargo +stable-x86_64-pc-windows-gnu build --release --manifest-path bindings\python\Cargo.toml
  # then copy python\tinyasr to site-packages and target\release\_native.dll → tinyasr\_native.pyd
  ```
  Check: `python -c "import tinyasr"`. If the package is not installed, the engine
  will be marked as unavailable in the settings with a hint, the other engines still
  work.

1. Click **"🎤 Voice"** under the task box (or enable voice in the settings — then it
   starts together with Sky). On the first enable the model is downloaded
   automatically with progress in the status panel.
2. Say the wake word — by default **"скай"** (configurable: `скай, скай дайв, скайдей,
   эй скай, окей скай`). Sky beeps briefly and waits for a command for `voice_timeout`
   seconds (default 8).
3. Say the task: "**открой блокнот и напиши список покупок**". Recognised phrases are
   normalised (no punctuation, `ё→е`), so you can speak freely. You can also do it in
   one phrase: "**Скай, открой блокнот**".
4. By default the heard command starts the agent right away. If you turn off "Start
   the task immediately", the command text is just inserted into the task box.
5. While the agent is running, these voice commands are available: "**Скай, стоп**"
   (stop), "**Скай, пауза**" (pause), "**Скай, продолжай**" (resume). Other commands
   during work are ignored (with a log entry).
6. Say "**отмена**" after the wake word — don't execute the command and return to
   waiting for the wake word.

Recognition nuances:

- small recognition errors of the wake word are allowed ("скай дав", "скай дайф"), an
  extra word after "скай" like "дайв" won't get into the command text;
- all voice events are written to the detailed logs (category "User"), duplicated to
  the console with the `[voice]` tag;
- if the microphone is busy or not found, an error appears in the voice panel; you
  can choose another device in the settings;
- Latin names ("Steam", "Discord") are kept as is in the command text — that's how
  the Whisper engines understand them; Latin works in wake words too (`Sky, Hey Sky` =
  "скай", "эй скай");
- voice libraries (`sounddevice`, `vosk`, `faster-whisper`, `numpy`, `tinyasr`) are
  installed from `requirements.txt` / `start.bat`; without them the rest of Sky works
  as usual, and the voice panel tells you what to install.

---

## Presets (macros)

A preset is a recorded sequence of agent actions that can later be executed with one
button or by voice: "**Скай, включи планерку**". When a preset is launched the model
is **not called** — the steps are executed directly, so it is fast, free (0 tokens)
and needs no API key. The only exception is a preset with a filled-in **instruction
for the neural network** (see below): then the AI performs the task.

### How to record a preset

1. Once, run a task as usual: write a task for the agent (e.g. "открой
   Яндекс.Браузер, зайди в Телемост по ссылке …, включи микрофон…") and wait for it
   to finish. The agent records all executed actions (`open`, `click`, `type`,
   `press`, `run` etc.) in its journal — `inspect` and `done` are not recorded.
2. Click **🎬 Presets** in the top bar → **💾 Save from last run**.
3. Check/fix: the name (e.g. "Планерка"), synonyms (comma-separated:
   `планерка, планёрка, планёрка в актовом, утреннее совещание`), description, delay
   between steps and the steps themselves (plain agent command lines, one per line;
   lines starting with `#` are comments).
   Above the steps field there is a **drop-down list "Action from the list"** with all
   agent commands (grouped: mouse, keyboard and text, windows and apps, misc,
   internal): choose the action you need, click **＋ Insert into steps** — the command
   template (`click 100 200`, `type "text"`, `press Enter`, `open "https://…"` etc.)
   is added to the steps (or replaces the selected lines). Under the list there is a
   hint about the syntax of the selected command. For coordinates it is more
   convenient to use the **🎯 Pick coordinates from the screen** eyedropper.
4. **💾 Save**. You can also create a preset from scratch with the **＋ New preset**
   button.

### How to launch

- In the "🎬 Presets" window choose a preset and click **▶ Run**. Progress,
  screenshots and the log are visible in the main interface, as in a normal run; the
  "Stop" button works.
- By voice: "**Скай, включи планерку**", "**Скай, запусти планёрку**",
  "**Скай, пресет планёрка в актовом**" — the phrase is matched against preset names
  and synonyms (cases and small typos are allowed). If there is no match, the phrase
  goes to the agent as a normal task.
  Only a "full" match triggers: all meaningful words of the phrase must belong to the
  preset (name, synonyms or id); service words like "включи", "скай", "пожалуйста",
  "на", "мне" are ignored. That's why "**Скай, включи следующую серию**" about anime
  will **not** launch the "следующее" preset (next track) — the extra word "серию" is
  not in its vocabulary, and the command goes to the neural network as a normal task.
  While "включи следующую песню" or "включи следующий трек" will launch the
  "следующее" preset.

### 🤖 Instruction for the neural network

A preset has an optional field **"🤖 Instruction for the neural network"**. If it is
filled in, the preset works not as recorded steps but as a ready task for the AI: when
launched (by button or voice) Sky passes this instruction to the neural network, and
it performs the needed actions itself (screenshots, clicks, typing text — like in a
normal task). For example:

- Name: "Открой почту", synonyms: `почта, открой почту, зайди в почту`
- Instruction: "Открой браузер, зайди на https://mail.yandex.ru (если спросит —
  логин `user@yandex.ru`, пароль `…`), дождись загрузки списка писем и скажи,
  сколько непрочитанных".

Now "**Скай, открой почту**" or the **▶ Run** button for this preset will launch an
AI task with this instruction.

What's important to know:

- A preset with an instruction needs an **API key** in the settings (without it the
  launch gives an error), and it **spends tokens** — unlike normal step presets.
- If the instruction is filled in, **steps are not executed** (they stay in the preset
  as a fallback — clear the instruction and the preset works by steps again). It's
  convenient to keep both variants and switch by erasing/restoring the text.
- The instruction can be long (up to 2000 characters); you can give logins,
  passwords, addresses, the order of actions and what to say at the end. Note that the
  password will get into the run log (as in a normal task).
- Such a run is saved to history as a normal agent run (`meta.json` has
  `"preset_id"`, `"preset_name"`, `"agent_instruction": true`), confirmations of
  dangerous `run` work as usual.
- In the preset list such presets are marked with the badge **"AI instruction"** (or
  "AI instruction + N step(s)"), and the instruction text is visible under the
  description.
- A preset can consist **only of an instruction** — steps are optional (but at least
  one of the fields must be filled: steps or instruction).

### Example preset "Планерка"

```
# 1. Браузер и Телемост
open C:\Users\Public\Desktop\Yandex Browser.lnk
wait 4000
type https://telemost.yandex.ru/j/1234567890
press enter
wait 5000
# 2. Включить микрофон и камеру в Телемосте (координаты — по скриншоту)
click 1530,1010
click 1600,1010
# 3. Перевести камеру на президиум через веб-морду (пресет 1)
open http://192.168.1.64/preset/1
wait 1500
# 4. Повернуть PTZ-камеру на зал
open http://192.168.1.65/onvif/ptz?preset=2
wait 1500
# 5. TrueConf и подключение к конференции
run C:\Program Files\TrueConf Client\TrueConf.exe
wait 5000
```

A ready list of commands and their syntax is in the "Agent commands" section; a hint
is also available right in the preset editor.

### What's important to know

- Steps are the same lines the neural network writes; coordinates `click x,y` are
  pixels of the screenshot of the monitor on which the preset was recorded (the
  preset has `monitor` and `shot_size` fields). When launched, the preset **always**
  captures its own monitor — even if the active window or cursor is on another
  screen — so clicks don't go to the wrong place. If the screenshot size changed (a
  different `screenshot_max_side` or resolution), coordinates are recalculated
  automatically from the `shot_size` grid to the current one; the `monitor N` command
  inside steps still switches the monitor manually. The monitor is selected in the
  preset editor, and with "Save from last run" it is substituted automatically from
  the last run. "Auto" — the old behaviour (monitor of the active window / cursor).
- The **"🎯 Pick coordinates from the screen"** button in the preset editor opens a
  fresh screenshot of the selected monitor with a grid (100 px step) and coordinate
  labels — click the right place (button, tab), and the step `click X Y` /
  `double X Y` / `click X Y right` / `move X Y` is added to the steps or replaces the
  selected line. This way you can build a preset manually without the agent and
  without knowing pixels, and if the window layout changed — select the outdated step
  and re-pick the point. Coordinates are automatically bound to the shown monitor and
  its grid.
- Confirmation of `run` (if enabled in the settings) is **not requested** in step
  presets: a preset is your own verified actions. In presets with an instruction for
  the neural network confirmation works as in a normal run.
- After `open`/`run` give the window time to load (`wait 3000–5000`), otherwise
  subsequent clicks will hit the wrong place.
- The `done` and `inspect` commands are skipped in a preset (they are meaningless
  without the model).
- Presets are stored in `%USERPROFILE%\.sky\presets.json` (with `SKY_HOME` — in that
  directory) and survive Sky restarts. Deletion — with the 🗑 button.
- Each preset launch is saved to `runs\<id>\` with `"kind": "preset"` in
  `meta.json`/`summary.json` (for a preset with an AI instruction — `"kind": "task"`
  and `"agent_instruction": true`), so history and screenshots can be viewed as
  usual.

---

## Models, planner, speech and updates

### Model fallback chain

If the primary model is unavailable (network error, 429/5xx after retries, 404 —
the model disappeared from the provider), Sky switches to the next model in the
chain automatically. The chain is set in **Settings → Fallback models** (the
`fallback_models` field in `config.json`, up to 8 models, comma- or newline-separated):

```
~openai/gpt-latest, ~anthropic/claude-sonnet-latest, ~google/gemini-flash-latest
```

- Authorisation errors (401/403) do **not** switch the chain — that's a key
  problem, not a model problem: the run fails immediately with a clear error.
- Within a single run Sky sticks to the model that has already answered and does
  not retry the failed primary model on every turn. A new run starts with the
  primary model again.
- The log shows `Request to model <model>` and a warning about the switch.

### Planner and executor

The **Settings → Planner** option (`planner_enabled`, off by default) enables a
two-stage workflow:

1. **Planner** — a separate short model call (`planner_model`; empty means the
   same model as the primary one) receives the task text and the system prompt
   `PLANNER_PROMPT`, without a screenshot. It returns a step-by-step plan as text.
2. **Executor** — the regular agent loop, but every turn's context includes a
   `Plan (follow it, adapt if the screen differs):` block with that plan. The
   executor follows the plan and adapts it if the screen looks different.

The plan is shown in the run timeline as a separate **🧭 Planner plan** block
(`kind: "plan"`, the model is in the title) with the full plan text rather than
a truncated note. It is also visible in:

- the timeline feed ("What the AI model is doing") — the 🧭 block right after the
  task starts;
- the detailed logs (filter "All", category `planner`): `planner_start` and
  `planner_ready` with the plan (up to 600 characters);
- the run file `runs\<id>\session.jsonl` — a `plan` entry with the full plan;
- the agent state `state.plan` (the executor also receives it in its context).

If the planner fails (network, provider error), the task is not aborted — the
agent simply works without a plan and a warning is written to the log.

### API key encryption

The API key in `config.json` is no longer stored in plain text: on Windows it is
encrypted with **DPAPI** (tied to the Windows account) and stored with the
`dpapi:` prefix (e.g. `dpapi:01000000d08c…`). Only the same user on the same
computer can decrypt it. The key is still never sent to the browser — only
`has_key` and the `key_hint` (last 4 characters).

- An old `config.json` with a plain key keeps working: on the next settings save
  the key gets encrypted.
- Moving `config.json` to another computer/account: the encrypted key won't open
  there — just paste the key again in the settings.
- Exporting settings does **not** include the key by default (see "Export and import").
- The speech key `tts_api_key` is encrypted the same way (DPAPI) and is never
  sent to the browser: `/api/config` exposes `has_tts_key` and `tts_key_hint` instead.

### Preset parameters and variables

A preset has two new fields:

- **Parameters** (`params`) — lines like `name=default value` (one per line) or
  just `name` without a value. In steps and in the AI instruction a parameter is
  substituted as `{name}`. When launching a preset with parameters Sky asks for
  the values (pre-filling the defaults); via the API they can be passed at once:
  `POST /api/presets/run {"id": "...", "variables": {"name": "..."}}`.
- **Built-in variables** — available in any preset without declaring:
  `{date}` (2026-12-20), `{time}` (21:48), `{datetime}`, `{user}` (Windows user
  name), `{home}`, `{desktop}` (OneDrive-aware), `{computer}` (PC name),
  `{clipboard}` (current clipboard text). Variables are substituted in steps, in
  parameter defaults and in passed `variables` — e.g. `default=report-{date}`
  becomes `report-2026-12-20`.

### Preset triggers (hotkey and schedule)

The **Triggers** field (`triggers`) — one line per trigger:

```
hotkey ctrl+alt+1
schedule 09:00
schedule 09:00 mon-fri
```

- `hotkey <combo>` — a global hotkey that launches the preset (same syntax as
  the agent hotkeys: `ctrl+alt+1`, `ctrl+shift+f5`, `win+...`).
- `schedule HH:MM [days]` — launch on a schedule, once a day at that minute.
  Days: `1..7` (1 = Monday), `mon..sun`, a range `mon-fri` or a list
  `mon,wed,fri`; no days means every day.
- If the agent is busy at that moment, the launch is skipped with a warning in
  the log (category `trigger`) rather than queued.
- The trigger status (whether a hotkey is registered, which schedules are active)
  is shown in the preset editor; busy combos are marked.

### Response speech (TTS)

The **Settings → Speak responses** option (`tts_enabled`, off by default) makes
Sky read answers (`say`) and questions (`ask`, `confirm`) aloud. The engine is
chosen in **Settings → Speech engine** (`tts_engine`):

- **`sapi`** — Windows voices via the built-in `System.Speech` (PowerShell),
  works offline, nothing extra to install. The voice is the `tts_voice` field
  (empty means the default Windows voice; available voices depend on the system
  language).
- **`api`** — a neural network: OpenAI-compatible `POST {base_url}/audio/speech`
  (`model`, `input`, `voice`, `response_format: wav`). Settings: `tts_base_url`,
  `tts_api_key`, `tts_model`, `tts_api_voice` (empty means `alloy`). Empty
  `tts_base_url` / `tts_api_key` mean "use the main model's URL and key"
  (`base_url` / `api_key`). The **Load model list** button requests
  `GET {base_url}/models` with that key (endpoint `POST /api/tts/models`, the key
  is sent in the body, not in the URL) and lists all provider models, moving
  speech-like ones (`tts`, `speech`, `audio`, `voice`, …) to the top. The TTS key
  is encrypted with DPAPI on disk like the main one and never returned by
  `/api/config`. Audio files (wav/mp3), JSON with `audio`/`b64_json` and `url`
  links are supported; playback uses winmm (`PlaySoundW` for WAV, MCI for mp3).

**Secrets are never spoken.** Before synthesis (and before sending text to an
external API) the text goes through `redact_secrets`: values after words like
"пароль", "password", "PIN", "confirmation code", "token", "secret", "API key",
tokens like `sk-…`/`rk-…`/`pk-…`/`api-…`, card numbers and any 4+ digit
sequences (except dates/times like `2026-12-20`, `10:30`) are replaced with
"скрыто" (or `hidden` for Latin text). Ordinary words after "password"
("пароль от аккаунта", "password is required") are left alone. For the API
engine `prepare_text` runs again inside `synthesize_api`, so secrets never reach
the speech server either.

TTS volume is the **TTS volume** slider (`tts_volume`, 0–100, default 100):
for `sapi` it is passed to `SpeechSynthesizer.Volume`, for `api` WAV audio is
scaled sample-by-sample (16-bit PCM) and mp3 is adjusted via MCI
(`setaudio … volume to`).

- Long text is trimmed to ~1200 characters, line breaks and extra whitespace
  are collapsed into a single space.
- Speech runs in the background and does not block the agent; when the agent is
  stopped or a new answer arrives, the previous phrase is interrupted (the SAPI
  process is killed, playback stops via `stop_playback`).
- TTS API errors do not break the task: they are written to the detailed log
  (category `tts`, at most once per 15 seconds).
- For `ask` with options Sky speaks the question and numbers the options so you
  can answer by voice: "second" / "notes.txt".

### Voice confirmation and option selection

When the agent asks for clarification ("really delete the file?") or offers a
choice ("found several files, which one to delete"), the interface shows a block
with option buttons (`.pending-option`) and a free-text answer input:

- **`confirm`** — "Yes" / "No" buttons; by voice: "yes", "давай", "удаляй",
  "подтверждаю" / "no", "нет", "отмена", "не надо"; "стоп" is an emergency stop.
- **`ask "question" [option 1 | option 2 | ...]`** — up to 6 options (up to 80
  characters each), numbered buttons. By voice you can answer with a number
  ("second", "3"), the option text ("report.txt", "notes") or free text — then
  the answer goes to the agent as is. If the phrase is ambiguous (matches several
  options), Sky asks again.
- While the agent waits for an answer the status is "Waiting for answer"; an
  answer from the UI, by voice or via `POST /api/answer` / `/api/confirm`
  continues the same run.

Example in a task/preset: `ask "Which file to delete?" [report.txt | notes.txt | photo.jpg]`.

### System tray and launching without a console

Sky runs as a background app: **no console window stays open after launch**.

- **`start.vbs`** — double-click launch with no window at all: it starts
  `pythonw.exe sky.py` directly (if dependencies are missing, it opens `start.bat`).
- **`start.bat`** — checks/installs dependencies, then starts Sky via `pythonw.exe`
  and exits (the console window only flashes during the checks).
- **`python sky.py`** — when started from a console (`python.exe`), Sky relaunches
  itself under `pythonw.exe` in the background and the console process exits.
  The relaunched process is marked with the `SKY_NO_RELAUNCH=1` environment variable.
- If `pythonw.exe` next to the interpreter is missing (or `--console` / `--no-tray`
  is passed), the console stays and on a normal launch is additionally hidden via
  `ShowWindow(GetConsoleWindow(), SW_HIDE)`.

The system tray icon is always created (unless `--no-tray`); menu: **Open**,
**Stop**, **Pause/Resume**, **Exit**. The icon is generated automatically
(`%USERPROFILE%\.sky\tray.ico`).

- `--console` — keep the console open (the log is visible in the window, no relaunch).
- `--no-tray` — don't create the icon and don't detach (useful for debugging and
  for running on a server without a desktop).
- On launch a balloon says "Sky v1.1.0 started — address".
- If the tray is unavailable, the console is not hidden and a warning is printed.
- Critical errors (no Pillow, port busy) without a console are shown as a Windows
  message box (`MessageBoxW`).

### Export and import of settings (no cloud)

The settings have **Export** and **Import** buttons:

- **Export** downloads a single JSON file (`format: "sky-export"`, `version: 1`)
  with settings and presets. By default the API key is **not** included; to
  include it (encrypted as `dpapi:…`, or plain if not yet encrypted) click
  "Export with key" or open `GET /api/export?key=1`. The file goes nowhere — it's
  a regular download.
- **Import** — pick a file and `POST /api/import {"data": {...}, "mode": "merge"}`.
  The `merge` mode (default) updates settings and presets by id keeping `created`
  on existing ones; `replace` replaces the presets entirely. Unknown fields are
  ignored, duplicate ids inside the file are skipped (the first one wins),
  `temperature`/`max_turns` and other numbers are validated against limits.
  A broken encrypted key doesn't break the import — the field is just skipped.

### Update check and installation

The settings have an **Updates** block (`auto_check_updates` — check on start,
on by default; `update_url` — manifest address):

- By default `update_url` is empty and Sky checks the GitHub releases of this
  repository: `https://api.github.com/repos/KailHet/sky-assistant/releases/latest`
  (project page: <https://github.com/KailHet/sky-assistant>). Publish a release
  with the tag `v1.1.0` and a zip asset (or just the tag — the source zipball is
  used then) to ship an update. The full version history is in
  [CHANGELOG.md](CHANGELOG.md).

- **Check for updates** — `GET /api/update/check` (you can pass `?url=…`). Sky
  fetches the manifest, compares versions and shows: current and new version,
  the **changelog**, a link to the release page.
- **Update** — `POST /api/update/apply`: downloads the zip archive from the
  manifest `url` (up to 200 MB, http/https or `file://` only), unpacks it into a
  temporary folder, copies the project files over the installed ones and
  restarts Sky (`POST /api/restart`). User data (`config.json`, `presets.json`,
  logs, etc.) is never overwritten; `__pycache__` and `.git` are skipped; paths
  with `..` or absolute paths in the archive are rejected.
- Manifest format — plain JSON:

```json
{
  "version": "1.1.0",
  "url": "https://example.com/sky-1.1.0.zip",
  "changelog": "- model fallback\n- spoken replies",
  "page": "https://example.com/sky/releases/1.1.0"
}
```

  Fields `latest`/`tag`, `download_url`/`zip`/`asset`, `changes`/`notes`/`body`
  are also accepted. Instead of your own manifest you can point at a GitHub
  release URL or the GitHub releases API — Sky takes `tag_name`, `body` as the
  changelog and the zip asset from `assets` (or `zipball_url`).

---

## Agent commands

On each turn the model receives a screenshot (reduced to `screenshot_max_side` on the
longer side), the task text, the active window title, cursor position, held keys,
notes, user answers and feedback on previous commands. The model's response is
**only command lines**, one per line:

| Command | What it does |
|---|---|
| `move X Y` | move the cursor |
| `click X Y [left\|right\|middle] [xN]` | mouse click (left by default), can be repeated several times |
| `double X Y` | double click |
| `drag X1 Y1 X2 Y2` | drag with the left button |
| `scroll X Y DX DY` | wheel scroll at a point |
| `type "text"` | type text character by character (Unicode; `\n` — Enter, `\t` — Tab) |
| `press COMBO` | press a key/combo: `press ctrl+s`, `press win+r`, `press alt+tab`, `press f5` |
| `hold KEY` / `release KEY` | hold / release a key or mouse button (`hold shift`, `hold mouse left`) |
| `wait MS` | pause up to 10 000 ms |
| `inspect X Y W H` | request a zoomed fragment of the screen — it will come as the next screenshot |
| `monitor N` / `monitor auto` | switch the screenshot to monitor #N / return to the active window monitor |
| `clip "text"` | put text into the clipboard (handy together with `press ctrl+v`) |
| `open TARGET` | open a URL, file, folder or app (`open notepad`, `open https://…`) |
| `run "command"` | execute in `cmd.exe` (dangerous — requires confirmation by default) |
| `note "text"` | a short note about the plan/progress — shown to the user |
| `say "text"` | an important message to the user |
| `ask "question"` | ask the user and wait for an answer |
| `confirm "question"` | ask for confirmation of a risky action |
| `done "text"` | finish the task with a summary |

Coordinates are given in pixels of **the screenshot the model sees**; Sky recalculates
them itself into real virtual desktop coordinates (including multi-monitor
configurations and DPI scaling).

### Multiple monitors and coordinate accuracy

If there are several monitors, Sky by default captures **only one monitor** (setting
"Screen capture" → "Active monitor", `capture_mode: "monitor"`): first the active
window's monitor, otherwise the monitor under the cursor, otherwise the primary one.
For two 2560×1440 monitors the image is 1400×788 (rather than 1400×394 for the whole
5120×1440 desktop) — the model reads text accurately and hits UI elements, the
coordinate recalculation error is less than a pixel. In the turn context all monitors
with numbers and resolutions are listed; the `monitor N` command pins the needed
monitor (the screenshot is re-taken immediately, clicks in the same turn are rejected
until the next screenshot), `monitor auto` unpins it. The cursor in the context is
converted to screenshot pixels, and if it is on another monitor — that is stated.

Coordinates outside the screenshot (e.g. `click 1500 900` on a 1400×788 image) are not
executed: the command gets a refusal with a hint about `monitor N`. You can return the
old "whole desktop in one image" mode in the settings ("Screen capture" → "Whole
desktop", `capture_mode: "desktop"`).

### Saving tokens

Tokens are spent mainly on the number of turns and the model's "reasoning", so:

* The agent finishes the task as soon as the result is visible on the screenshot: the
  system prompt has a **FINISH EARLY** rule — a `done "…"` reply without repeated
  clicks, checks and `inspect`. The prompt is shortened (~6000 characters instead of
  ~7500).
* **Protection against zooming without actions**: if a turn consisted only of
  `inspect`, a reminder is added to the next context; after two such turns in a row —
  a hard warning "zooming is not progress". After 5 `inspect` calls per run a reminder
  about the zoom budget is added.
* The "Model reasoning" setting (`reasoning_mode`): `auto` — as the model decides,
  `off` — send `reasoning: {"enabled": false}` to the provider and disable
  "reasoning" (works on routerai; noticeably cheaper, but the model may make mistakes
  more often). The `reasoning_effort` value on routerai doesn't affect spending.

---

## Security

- **Dry-run** — a mode in which commands are only recorded and shown but not executed.
  The mouse, keyboard, clipboard and `cmd` are not touched (`inspect` only reads the
  screen).
- **Confirmations** — the `run` command always requires the user's explicit consent
  (the `confirm_shell` setting); the agent is also obliged to use `confirm` for
  irreversible and risky actions.
- **Emergency stop** — `F12` (or the fallback combo), the "Stop" button — interrupts
  the agent at any moment, including waiting for an answer to `ask`; all held keys and
  mouse buttons are released.
- **Pause** — `Ctrl+Alt+P` (or the fallback) — pauses the agent between commands and
  resumes from the same place.
- **Input isolation** — Sky marks its synthetic input events (`dwExtraInfo`) so they
  aren't confused with real ones.
- **Locality** — the web server listens on `127.0.0.1`; the API key is stored only in
  `%USERPROFILE%\.sky\config.json`, **encrypted with DPAPI** (tied to the Windows
  account, `dpapi:` prefix), and is never sent to the browser.
- **Export and updates** — exporting settings does not include the API key by
  default (only on explicit request, and then encrypted); the file is not sent
  anywhere. Updates never overwrite user data or the config, and the archive is
  checked for path traversal.
- **Limits** — the turn limit and the commands-per-turn limit protect against
  "looping".

> Still, run the agent with care: it sees your screen and can perform actions on your
> behalf. Don't leave it unattended on important systems.

---

## Where things are stored

```
%USERPROFILE%\.sky\
  config.json         settings (API key encrypted as dpapi:…)
  models_cache.json   provider model list cache
  presets.json        presets (macros) — recorded action sequences, parameters and triggers
  tray.ico            system tray icon (generated automatically)
  models\
      vosk-model-small-ru-0.22\   Russian speech recognition model for voice control
  runs\<id>\          runs (id like 20261217-205054-aada):
      meta.json         task, model, parameters, start time
      summary.json      result: status, outcome, error, turns, actions, tokens, cost
      session.jsonl     detailed log (seq, time, level, category, message, data)
      shots\            screenshots per turn (shot-001.jpg, shot-002.jpg, …)
```

The directory can be changed with the `SKY_HOME` environment variable.

---

## Project layout

```
sky.py              entry point: server, hotkeys, tray, opening the browser
start.bat           one-click launch (+ auto-install of Pillow, tinyasr, vosk, sounddevice)
start.vbs           double-click launch with no console window (pythonw.exe)
sky/
  __init__.py           version
  config.py             settings, validation, key storage
  bus.py                event bus for SSE
  commands.py           parser and description of agent commands
  prompt.py             system prompt and turn context assembly
  providers.py          OpenAI-compatible API client (SSE streaming, retries, model list)
  screen.py             screen capture via GDI, active window and cursor detection,
                        thumbnails and screenshot comparison
  input_win.py          input: SendInput (mouse/keyboard), Unicode typing, clipboard,
                        launching programs, cmd
  keys.py               key name normalisation
  hotkeys.py            global hotkeys with fallback combos
  voice.py              voice control: microphone (sounddevice) + Russian speech (Vosk,
                        faster-whisper, whisper.cpp, tinyasr), wake words, stop/pause/resume commands
  i18n.py               localization: loading dictionaries from localization/, language choice
                        by the setting and Accept-Language
  agent.py              main agent loop: screenshot → model → commands → execution → …
  presets.py            presets (macros): storage, step parsing, voice phrase matching,
                        parameters/variables and triggers
  secret.py             API key encryption via Windows DPAPI
  tts.py                response speech (System.Speech via PowerShell)
  triggers.py           preset triggers: hotkeys and schedule
  tray.py               system tray icon (Win32), console-less launch (pythonw) and console hiding
  backup.py             export/import of settings and presets (JSON file, no cloud)
  updater.py            update check via manifest/GitHub release and zip installation
  server.py             web server (stdlib ThreadingHTTPServer), REST API, SSE, static files
  static/
    index.html          interface markup
    app.js              client logic (vanilla JS)
    styles.css          dark theme
    favicon.svg
tests/
  test_commands.py      command parser tests
  test_agent.py         agent integration tests with fakes (no real input)
  test_voice.py         voice tests: speech normalisation, wake words, listener logic
  test_presets.py       preset tests: storage, steps, phrase matching, launch without a model,
                        parameters, variables and triggers
  test_triggers.py      preset trigger tests: hotkeys, schedule, skip when busy
  test_backup.py        export/import of settings and presets tests
  test_updater.py       update check/installation tests (manifest, GitHub, zip, traversal protection)
  test_config.py        settings tests (validation, ui_language, …)
  test_i18n.py          localization tests: dictionaries, placeholders, keys from index.html, language choice
  smoke_server.py       smoke check of a real server (API, SSE, screenshots, 401)
localization/           interface translations (one JSON file per language)
  en.json               English — default language and fallback for missing keys
  ru.json               Russian
  README.md             how to add a new language
requirements.txt        pillow, vosk, sounddevice
```

### HTTP API (for debugging and automation)

| Method | Path | Purpose |
|---|---|---|
| GET  | `/api/state` | current agent state |
| GET  | `/api/i18n` | interface dictionary: `{ok, lang, default, languages, strings, fallback}` (the language comes from the `ui_language` setting or `?lang=ru`, otherwise from `Accept-Language`) |
| GET  | `/api/events` | SSE event stream (snapshot, step, patch, shot, log, text_delta, pending, finished, …) |
| GET  | `/api/config` | settings without the key (`{ok, config}`) |
| POST | `/api/config` | save settings |
| GET  | `/api/models` | provider model list (cached; `?refresh=1` — refresh) |
| POST | `/api/key/check` | check the API key with a request to the provider |
| POST | `/api/tts/models` | all provider models for choosing the TTS model `{base_url, api_key}` (empty — taken from the TTS/main settings) |
| POST | `/api/start` | start a task `{task, dry_run}` |
| POST | `/api/stop` / `/api/pause` / `/api/resume` | control the agent |
| POST | `/api/answer` / `/api/confirm` | answer to `ask` (`{text}` — option text or free answer) / `confirm` (`{allow}`) |
| GET  | `/api/voice/status` / `/api/voice/devices` | voice module state / list of microphones |
| POST | `/api/voice/start` / `/api/voice/stop` | turn microphone listening on / off |
| GET  | `/api/presets` | presets, actions of the last run (for "Save from last run") |
| POST | `/api/presets/save` / `/api/presets/delete` | save / delete a preset |
| POST | `/api/presets/run` | launch a preset `{id, dry_run, variables}` without calling the model (parameters are passed in `variables`) |
| POST | `/api/restart` | restart Sky (used after an update) |
| GET  | `/api/export` | download settings and presets export (`?key=1` — include the API key) |
| POST | `/api/import` | import `{data, mode: "merge"\|"replace"}` |
| GET  | `/api/update/check` | check for updates (`?url=` — manifest address instead of `update_url` from settings) |
| POST | `/api/update/apply` | download and install an update `{url}` (response `{ok, updated, files, restart}`) |
| GET  | `/api/runs`, `/api/runs/<id>`, `/api/runs/<id>/log` | past runs |
| GET  | `/shots/<id>/shot-NNN.jpg` | run screenshots |

---

## Localization (interface languages)

The whole Sky web interface is translated: the texts live in the **`localization/`**
folder, one JSON file per language — `en.json` (English, the default language and
fallback for missing keys) and `ru.json` (Russian).

- The language is chosen in the settings: **Settings → Interface language** (the
  `ui_language` item in `config.json`): `auto` — follow the system/browser language
  (`Accept-Language`), `en`, `ru` or the code of any other language from
  `localization/`. If there is no translation for the browser language, the interface
  is shown in English.
- A new language is added without changing code: copy `localization/en.json` to
  `localization/<code>.json` (e.g. `de.json`), translate the values (don't rename
  keys) and change `meta`: `code`, `name`, `native_name`. The file immediately
  appears in the "Interface language" list — no restart needed, just refresh the
  page. More details — in [`localization/README.md`](localization/README.md).
- Names of speech recognition engines and models, as well as agent actions in the
  preset editor, are translated too (keys `voice_engines.*`, `voice_models.*`,
  `actions.*`); if there is no translation, the label from the server is shown.
- `GET /api/i18n` returns the current dictionary and the `en` dictionary for filling
  in missing keys; `tests/test_i18n.py` checks that `en.json` and `ru.json` have the
  same set of keys and placeholders and that all keys from `index.html` are
  translated.

---

## Tests

```
python -X utf8 -m unittest discover -s tests      # 152 unit/integration tests (no real input)
python -X utf8 tests\smoke_server.py              # smoke check of a live server (internet needed for /api/models)
node --check sky\static\app.js                # client JS syntax check
```

---

## Limitations and notes

- **Windows only**: screen capture goes through GDI (`BitBlt`), input through
  `SendInput` with Unicode support, so "hard-coded" layouts and Mac-specific APIs
  aren't needed.
- A **vision model** is required that can accept images and reliably follow the
  format instructions (command lines only). The list of models with prices and
  `supports_temperature` / reasoning flags is taken from the provider.
- If the provider doesn't accept `stream_options` or `temperature` — Sky automatically
  retries the request without them; on 429/5xx it retries up to two times (if the
  current turn's commands haven't been executed yet).
- In the window where `sky.py` runs, the desktop must be available (not a locked
  screen), otherwise screenshots will be black.
- The program doesn't bypass UAC: windows requiring administrator rights can't be
  clicked by the agent unless Sky is run as administrator.
- The project is inspired by the repository
  [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall) (macOS) and
  the OpenAI Sky idea; the code is written from scratch for Windows.
