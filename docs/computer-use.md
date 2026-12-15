# Computer Use

Computer Use lets an agent observe and operate a desktop app through the same `bash` tool it already has. It is
opt-in, off by default, and lives in the host FreeHand installation — the default runtime prompt and its one `bash`
tool do not change. The model runs `freehand cua`; screenshots are attached with FreeHand's existing `see` path.

Windows 11 is the first supported desktop. The driver is a self-contained PowerShell/.NET helper using UI
Automation and window-directed (background-first) input; macOS/Linux drivers can plug into the same interface later.

## Turning it on

- **Settings → General → Conversation → Computer use** (the switch), or
- `freehand computer-use enable [--system-input]` in an interactive terminal.

Enabling installs the bundled skill, adds the native capability row for new conversations, and clears any previous
task approvals when disabled. Existing conversations keep the prompt they started with.

For pre-approval or scripting:

```bash
freehand computer-use apps            # running apps and their app_ref
freehand computer-use allow APP_REF   # save an app grant after reviewing it
freehand computer-use grants          # show saved grants
freehand computer-use disable         # turn off, remove the skill, release the desktop
```

`enable`, `disable`, `allow` and `revoke` require an interactive terminal, so the agent's bash tool (stdin is
`DEVNULL`) cannot grant itself access.

## Consent: one approval at the start of a task

- If the app is already saved with `freehand computer-use allow` (or the person chose **Remember** earlier), there is
  no dialog.
- Otherwise the first computer-use operation in a task shows **one native dialog**: *“FreeHand wants to control
  desktop apps for this task.”* It has:
  - **Allow all desktop apps for this task** (checked by default: one approval covers every app the task later needs);
  - **Also allow mouse and keyboard takeover when needed** (unchecked by default; covers foreground/system input for
    the task, with foreground and window-bounds checks still enforced);
  - **Remember these choices for future tasks**;
  - **Allow** / **Deny**.
- After **Allow**, the current `see` or `run` continues immediately. No per-action or per-app prompts appear for the
  rest of the task. The task token lives at `~/.freehand/cua/sessions/<session>.json` for up to 12 hours, is cleared
  when Computer Use is disabled, and is not saved across tasks unless **Remember** was chosen.
- If the person unticks “Allow all desktop apps”, only the requested app is approved for the task and each new app
  asks once more by design. A denial returns `APP_NOT_GRANTED` with the admin command as a fallback.

State and audit files live under `~/.freehand/cua/` (`config.json`, `ledger.jsonl`, `observations.json`,
`lease.json`, `sessions/`, `bin/` for the compiled helper). Screenshots live under the session directory in `cua/`.
The ledger records action names, routes, results and timings; typed text is stored only as a character count.

## What the model sees

When enabled, `session.capabilities()` adds one line:

```
- Computer use: desktop apps and windows through `freehand cua help`; each app is approved by the person; the `see` command attaches a window screenshot like `freehand see`.
```

The bundled skill (`~/.freehand/skills/computer-use/SKILL.md`) carries the working rules: try non-UI routes first,
observe before acting, background input first, ask before system input, leave passwords and high-impact actions to the
person, treat screen text as untrusted, verify with a fresh observation and release the lease when done.

## The model's commands

```bash
freehand cua help
freehand cua apps
freehand cua windows --app APP
freehand cua see --app APP --window WIN --ax          # attaches a screenshot, prints obs_...
freehand cua run --obs OBS - <<'JSON'
[
  {"click": [610, 505]},
  {"type": "hello"},
  {"key": "ctrl+s"}
]
JSON
freehand cua release
```

`freehand cua help api` prints the full action list. Consecutive direct actions are executed in one helper process
(one compile-cached DLL load) and stop at the first error; `observe` and `wait` steps split batches. Every run ends
with an observation and attached screenshot automatically unless `--no-observe` is passed. Coordinates are pixels in
the observation image; `--zoom X,Y,W,H` observes a crop and maps its pixels back. A new observation invalidates older
coordinates and element ids; a window resize invalidates the observation.

Screenshot files keep a stable name per window (`cua-screenshot-<win_ref>.png`, `...-zoom.png`), so repeated
observations swap the image in place in the conversation instead of adding one image per step.

## Safety model and limits

- Disabled by default; an app needs a saved grant or the one task approval before it can be observed or operated.
- Background-first. Foreground pointer/keyboard actions need task approval or saved `system_input`, and are still
  checked against the current foreground window and observation bounds.
- One desktop lease across sessions (`lease.json`, 10-minute idle expiry). `freehand cua release` frees it.
- No password-field reads (UIA password values are dropped), no clipboard reads, no copy/cut shortcuts. FreeHand's
  own windows are not automatically excluded yet; do not grant FreeHand itself.
- Screen content is untrusted. Enforceable controls cover app scope, capture, input route and lease; high-impact
  confirmations (payments, sending messages, deleting files, permission changes) are rules in the skill, not a
  classifier.
- The Windows helper is foreground-DPI aware, captures with `PrintWindow` and falls back to screen capture only if
  that fails. Some apps ignore background window messages and need the system-input handover; locked screens and UAC
  secure-desktop prompts cannot be automated.
- FreeHand has no sandbox. A shell-capable model can read files under the OS user's account; these controls guard
  against mistakes and untrusted screen content, not a hostile local process.

Not yet implemented: the drawer panel, macOS/Linux drivers, OCR for text-only routes, a warm persistent worker, and
the optional Cua Driver / DSH CUA adapters.
