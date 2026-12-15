# Computer Use

Computer Use lets an agent observe and operate a desktop app through the same `bash` tool it already has. It is
opt-in, off by default, and lives in the host FreeHand installation — the runtime prompt and its one `bash` tool do
not change. The model runs `freehand cua`; screenshots are attached with FreeHand's existing `see` path.

Windows 11 is the first supported desktop. The driver is a self-contained PowerShell/.NET helper using UI
Automation and window-directed (background-first) input; macOS/Linux drivers can plug into the same interface later.

## For the person

```bash
freehand computer-use enable                  # installs the bundled skill, adds the capability line
freehand computer-use apps                    # list running apps and their app_ref
freehand computer-use allow APP_REF           # save a grant after reviewing the app
freehand computer-use grants                  # show saved grants
freehand computer-use disable                 # turn off, remove the skill and release the desktop
```

`enable`, `disable`, `allow` and `revoke` require an interactive terminal, so the agent's bash tool (stdin is
`DEVNULL`) cannot grant itself access. `freehand computer-use enable --system-input` additionally permits foreground
mouse/keyboard actions; leave it off unless an app genuinely needs that route. The default mode is background input:
window messages and UI Automation patterns without moving your pointer.

An ungranted app fails with `APP_NOT_GRANTED` and names the app ref. Run `freehand computer-use allow APP_REF` in
your own terminal to approve it. Grants are stored in `~/.freehand/cua/config.json`. Revoke with
`freehand computer-use revoke APP_REF`.

State and audit files live under `~/.freehand/cua/` (`config.json`, `ledger.jsonl`, `observations.json`,
`lease.json`). Screenshots live under the session directory in `cua/`. The ledger records action names, routes,
results and timings; typed text is stored only as a character count.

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
  {"key": "ctrl+s"},
  {"observe": {"attach": true}}
]
JSON
freehand cua release
```

`freehand cua help api` prints the full action list. Coordinates are pixels in the observation image; `--zoom
X,Y,W,H` observes a crop and maps its pixels back. Any new observation invalidates older coordinates and element ids;
a window resize invalidates the observation. A run stops at the first error and reports the skipped actions.

Screenshot files keep a stable name per window (`cua-screenshot-<win_ref>.png`, `...-zoom.png`), so repeated
observations swap the image in place in the conversation instead of adding one image per step.

## Safety model and limits

- Disabled by default; every app needs a saved grant before it can be observed or operated.
- Background-first. Foreground pointer/keyboard actions need `system_input` enabled by the person and are still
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

Not yet implemented: the drawer panel, native OS permission dialogs, macOS/Linux drivers, OCR for text-only routes,
and the optional Cua Driver / DSH CUA adapters.
