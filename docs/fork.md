# This fork

This repository is a fork of [microsoft/FreeHand](https://github.com/microsoft/FreeHand). Upstream is kept as a
remote (`upstream`); `main` here is upstream v0.1.5 plus the work below.

![How the add-on host wires an add-on into FreeHand](fork-addons.svg)

## Why it exists

Three things upstream does not provide on this machine:

1. **The add-on host.** Upstream knows skills, MCP servers and hooks. Everything else a person installs (a CLI with a
   hook, a local service with a panel, a settings switch, a drawer tab) had to be hard-coded into `session.py`,
   `server.py`, `index.html`, `panels.js`, `workbench.js`, and copied into every packaged runtime. The fork adds
   `src/freehand/addons.py` and a few slots in the core so a module in `~/.freehand/addons/<id>/` with an
   `addon.json` manifest is wired in when FreeHand starts. See [Add-ons](usage.md#add-ons).
2. **Native Windows support.** The upstream branch here is `windows-native`: `winpty.py`, `runtime/osutil.py`
   (process jobs, `taskkill` trees, hidden console helpers), Windows install/desktop plumbing, and their tests.
3. **`freehand see`.** A session can attach an image to the next turn from bash (`freehand see path.png`).

The panels and subsystems that used to live in this tree (Memory, Senses, teamd, dons studio, Command Code meter,
Computer Use) are add-ons now; each lives in its own repository and is installed with `freehand addons install`.

## Install from this fork

```powershell
$env:FREEHAND_INSTALL_SPEC = "git+https://github.com/santera-pixel/FreeHand"
irm https://raw.githubusercontent.com/santera-pixel/FreeHand/main/install.ps1 | iex
```

`install.ps1` in this fork defaults to the fork, so its one-liner works without the environment variable too.

## Updates

```powershell
freehand update        # uv/pipx/pip re-pulls git+https://github.com/santera-pixel/FreeHand
freehand addons update # git pull every installed add-on
```

FreeHand records the git URL it was installed from, so `freehand update` follows this fork. Merging new upstream
releases is an ordinary `git fetch upstream && git merge upstream/main` in a clone of this repo.

## What changed in the tree

| Area | Where |
|---|---|
| add-on host | `src/freehand/addons.py`, `web/addons-api.js`, attachments in `cli.py`, `session.py`, `mcp.py`, `hooks.py`, `limits.py`, `ui.py`, `server.py`, `workbench.py`, `web/panels.js`, `web/workbench.js`, `web/app.js` |
| Windows-native layer | `winpty.py`, `runtime/osutil.py`, `runtime/`, `desktop/`, install and CI scripts |
| image input | `freehand see` in `cli.py`, `inputs.py`, `prompt.md` |
| docs | [Add-ons](usage.md#add-ons), [Capability cards](usage.md#capability-cards), [Configuration](config.md) |

## What the add-ons look like in the page

| Memory panel (`q` add-on) | Senses panel (`senses` add-on) |
|---|---|
| ![Memory panel](fork/memory-panel.png) | ![Senses panel](fork/senses-panel.png) |

| Team board (`freeagentteam` add-on) | Meter bar (`command-code-meter` add-on) |
|---|---|
| ![Team board](fork/team-board.png) | ![Meter bar](fork/meter-bar.png) |

## Add-ons built for this fork

| Add-on | Repository |
|---|---|
| host and manifest reference | [santera-pixel/freehand-addons](https://github.com/santera-pixel/freehand-addons) |
| code graph, memory and the Memory panel | [santera-pixel/q-freehand-addon](https://github.com/santera-pixel/q-freehand-addon) |
| video and audio perception | [santera-pixel/senses-freehand-addon](https://github.com/santera-pixel/senses-freehand-addon) |
| task-board teams (MCP + panel) | [santera-pixel/freeagentteam-freehand-addon](https://github.com/santera-pixel/freeagentteam-freehand-addon) |
| web research studio | [santera-pixel/dons-freehand-addon](https://github.com/santera-pixel/dons-freehand-addon) |
| desktop app control | [santera-pixel/computer-use-freehand-addon](https://github.com/santera-pixel/computer-use-freehand-addon) |
| Command Code plan and usage meter | [santera-pixel/command-code-meter-freehand-addon](https://github.com/santera-pixel/command-code-meter-freehand-addon) |

## License

FreeHand is MIT licensed; this fork keeps that license (see `LICENSE`).
