"""What the person types: slash-command and @file completion, image paths in a message, and `!command`."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PureWindowsPath
from typing import Any, Iterable

from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import FileHistory

from freehand import attachments
from freehand.runtime import osutil
from freehand.runtime.agent import IMAGE_TOKENS_EST, image_part, image_payload, image_size, truncate_middle, write_json
from freehand.session import GIT

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build",
             ".tox", ".next", "target"}
MAX_FILES = 20000
# Written by tools, never by a person: left out of @ suggestions even where nothing ignores them (no .gitignore).
GENERATED = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|node_modules)/"
                       r"|\.py[co]$|\.DS_Store$")
# Unquoted, a path runs to the first space a shell would split it at. No-break spaces are not such a space: macOS
# names screenshots "Screenshot 2026-11-03 at 11.27.37\u202fAM.png", and a terminal escapes the plain spaces of a
# dragged-in file but not that one.
IMAGE_RE = re.compile(r"""'([^']+?\.(?:png|jpe?g|gif|webp))'|"([^"]+?\.(?:png|jpe?g|gif|webp))"|"""
                      r"""((?:[^\s'"\\]|[\u00a0\u202f]|\\.)+\.(?:png|jpe?g|gif|webp))(?=$|[\s,.;:)!?])""", re.I)


def existing(raw: str, cwd: Path) -> Path | None:
    """The file *raw* names, relative to *cwd* unless absolute; a typed or copied screenshot name with a plain space
    before AM/PM also finds the file macOS wrote with a narrow no-break space there, and the other way round."""
    path = Path(raw).expanduser()
    path = path if path.is_absolute() else cwd / path
    try:
        if path.is_file():
            return path
        for a, b in ((" ", "\u202f"), ("\u202f", " ")):
            other = Path(re.sub(a + r"(?=[AP]M\.\w+$)", b, str(path)))
            if other != path and other.is_file():
                return other
    except OSError:         # Windows raises for a share that cannot be reached (a \\\\server\\share path)
        pass
    return None


def _image_file(raw: str, cwd: Path, *, shell_escaped: bool) -> Path | None:
    """Try the literal filename first: backslashes may be part of a POSIX name or a Windows path separator."""
    path = existing(raw, cwd)
    if path is not None:
        return path
    if sys.platform == "win32" and re.match(r"^/[a-zA-Z]/", raw):
        return _image_file(raw[1] + ":" + raw[2:], cwd, shell_escaped=shell_escaped)
    if PureWindowsPath(raw).is_absolute():
        if sys.platform == "win32":
            # Typed as in Git Bash, with its spaces escaped; every other backslash is a separator here.
            return existing(raw.replace("\\ ", " "), cwd) if shell_escaped and "\\ " in raw else None
        # Terminal can paste Windows paths into WSL unchanged; wslpath knows the actual drive and UNC mounts.
        if sys.platform != "linux":
            return None
        try:
            out = subprocess.run(["wslpath", "-a", "-u", raw], capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return None
        translated = out.stdout.rstrip("\r\n")
        if out.returncode == 0 and Path(translated).is_absolute():
            return existing(translated, cwd)
        return None
    if shell_escaped:
        unescaped = re.sub(r"\\(.)", r"\1", raw)
        if unescaped != raw:
            return existing(unescaped, cwd)
    return None


class FileIndex:
    """The project's files for @ completion: `git ls-files` (tracked and untracked, not ignored) in a repository,
    otherwise a walk that skips hidden and dependency directories. Refreshed at most every 15 seconds."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files: list[str] = []
        self.dirs: list[str] = []
        self.loaded = 0.0

    def list(self) -> list[str]:
        if time.time() - self.loaded > 15:
            self.files, self.loaded = self._scan(), time.time()
            # the folders the files are in, as "src/" ("look at @src/" is asked as often as about one file)
            self.dirs = sorted({f.rsplit("/", i)[0] + "/" for f in self.files
                                for i in range(1, f.count("/") + 1)})
        return self.files

    def _scan(self) -> list[str]:
        try:
            # NUL delimiters preserve names that Git otherwise quotes, including tabs, quotes and backslashes.
            out = subprocess.run([*GIT, "ls-files", "-z", "-co", "--exclude-standard"],
                                 cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=5)
            if out.returncode == 0:
                return [f for f in out.stdout.split("\0") if f and not GENERATED.search(f)][:MAX_FILES]
        except (OSError, subprocess.SubprocessError):
            pass
        found: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            rel = os.path.relpath(dirpath, self.root).replace(os.sep, "/")      # as git lists them, on Windows too
            found += [p for p in (f if rel == "." else f"{rel}/{f}" for f in filenames) if not GENERATED.search(p)]
            if len(found) >= MAX_FILES:
                break
        return found[:MAX_FILES]

    def matches(self, query: str, limit: int = 30) -> list[str]:
        q = query.lower()

        def rank(path: str) -> int | None:
            p, base = path.lower(), path.rsplit("/", 1)[-1].lower()
            if p.startswith(q):
                return 0
            if base.startswith(q):
                return 1
            if q in base:
                return 2
            if q in p:
                return 3
            it = iter(p)
            return 4 if all(ch in it for ch in q) else None     # the letters in order: a loose fuzzy match

        files = self.list()
        scored = [(r, len(p), p) for p in files + self.dirs for r in [rank(p.rstrip("/"))] if r is not None]
        return [p for _, _, p in sorted(scored)[:limit]]


class ProjectHistory(FileHistory):
    """What was sent, from every folder, in one file (FileHistory's format, each entry's comment line naming the
    folder it was sent from): ↑ and Ctrl-R go through this folder's messages first, newest first, then the rest."""

    def __init__(self, filename: str, cwd: Path) -> None:
        self.cwd = str(cwd)
        super().__init__(filename)

    def load_history_strings(self) -> Iterable[str]:
        here: list[str] = []
        elsewhere: list[str] = []
        lines: list[str] = []
        where = ""

        def add() -> None:
            if lines:
                (here if where == self.cwd else elsewhere).append("".join(lines)[:-1])

        if os.path.exists(self.filename):
            with open(self.filename, "rb") as f:
                for raw in f:
                    line = raw.decode("utf-8", errors="replace")
                    if line.startswith("+"):
                        lines.append(line[1:])
                        continue
                    add()
                    lines = []
                    if line.startswith("# "):
                        where = line[2:].split(" · ", 1)[1].strip() if " · " in line else ""
            add()
        return list(reversed(here)) + list(reversed(elsewhere))          # newest first: this folder's are newer

    def store_string(self, string: str) -> None:
        import datetime
        with open(self.filename, "ab") as f:
            f.write(f"\n# {datetime.datetime.now()} · {self.cwd}\n".encode("utf-8", errors="replace"))
            for line in string.split("\n"):
                f.write(f"+{line}\n".encode("utf-8", errors="replace"))


class InputCompleter(Completer):
    def __init__(self, commands: Iterable[str], files: FileIndex) -> None:
        self.commands = sorted(commands)
        self.files = files

    def get_completions(self, document: Any, complete_event: Any) -> Iterable[Completion]:
        text = document.text_before_cursor
        if text.startswith("/") and " " not in text:
            for cmd in self.commands:
                if cmd.startswith(text):
                    yield Completion(cmd, start_position=-len(text))
            return
        word = text.split()[-1] if text and not text[-1].isspace() else ""
        if word.startswith("@"):
            for path in self.files.matches(word[1:]):
                yield Completion("@" + path, start_position=-len(word), display=path)


def find_images(text: str, cwd: Path, max_bytes: int = attachments.OUTPUT_MAX, *,
                remaining: int = attachments.IMAGES_MAX) -> tuple[list[tuple[Path, bytes]], list[str]]:
    """Return the prepared bytes, so sending never reopens the unoptimized file."""
    images: list[tuple[Path, bytes]] = []
    problems: list[str] = []
    seen: set[Path] = set()
    for match in IMAGE_RE.finditer(text):
        raw = match.group(1) or match.group(2) or match.group(3)
        path = _image_file(raw, cwd, shell_escaped=match.group(3) is not None)
        if path is None or path in seen:
            continue
        seen.add(path)
        if len(images) >= remaining:
            problems.append(f"Only {attachments.IMAGES_MAX} images can be attached per message.")
            break
        try:
            images.append((path, attachments.prepare(attachments.read(path), max_bytes)))
        except (ValueError, OSError) as exc:
            problems.append(f"{path} was not attached ({exc})")
    return images, problems


SEE_TEXTY = {"screenshot", "screen", "diagram", "chart", "graph", "plot", "table", "doc", "document", "page", "text",
             "ocr", "scan", "map", "plan", "blueprint", "ui", "code", "interface", "window", "dashboard"}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _see_detail(path: Path, size: dict[str, int], detail: str | None) -> str:
    """Detail for seeing *path*: an explicit choice wins, a texty name keeps full detail, and anything else large
    starts cheap — escalating is one more `see --full`, which swaps the part in place at the same context cost."""
    if detail:
        return detail
    words = set(re.split(r"[^a-z0-9]+", path.stem.lower())) - {""}
    if words & SEE_TEXTY or max(size.get("w", 0), size.get("h", 0)) < 1024:
        return "auto"
    return "low"


def _see_sequence(path: Path) -> int:
    m = re.match(r"^(.*?)(\d+)(\D*)$", path.stem)
    if not m:
        return 0
    siblings = [p for p in path.parent.glob(m.group(1) + "*" + m.group(3) + ".*") if p.suffix.lower() in IMAGE_EXTS]
    return len(siblings) if len(siblings) > 1 else 0


def _see_context(items: list[dict[str, Any]]) -> tuple[dict[str, tuple[int, int, str]], dict[str, int]]:
    """Images already in a transcript by data URL, and items labelled with a bare file name by that name."""
    by_payload: dict[str, tuple[int, int, str]] = {}
    by_label: dict[str, int] = {}
    for i, item in enumerate(items):
        content = item.get("content")
        if not isinstance(content, list):
            continue
        for j, part in enumerate(content):
            if not isinstance(part, dict):
                continue
            payload = image_payload(part)
            if payload.startswith("data:") and payload not in by_payload:
                url = part.get("image_url")
                detail = str(part.get("detail") or (url.get("detail") if isinstance(url, dict) else None) or "auto")
                by_payload[payload] = (i, j, detail)
            if part.get("type") in ("text", "input_text", None) and isinstance(part.get("text"), str):
                by_label.setdefault(part["text"].strip(), i)
    return by_payload, by_label


def _see_set_detail(part: dict[str, Any], detail: str) -> None:
    url = part.get("image_url")
    if isinstance(url, dict):
        url["detail"] = detail
    elif part.get("type") == "input_image":
        part["detail"] = detail


def attach_seen_images(transcript_path: Path, raw_paths: Iterable[str], *, cwd: Path, max_bytes: int = 4_000_000,
                       detail: str | None = None, info_only: bool = False) -> tuple[str, bool]:
    """Attach images to a session transcript so the model sees them next turn (`freehand see`), or only report them.

    The name is looked at first: a file already in context is not sent again, a newer file with the same name swaps
    the old part in place instead of piling up, and a large non-text image starts at low detail. Returns a summary
    line per path and whether every path was fine. The transcript is written atomically, and only when it changed."""
    doc = json.loads(transcript_path.read_text(encoding="utf-8"))
    items = doc["items"] if isinstance(doc, dict) else doc
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError("expected a transcript with an items list")
    by_payload, by_label = _see_context(items)
    notes: list[str] = []
    pending: list[tuple[str, dict[str, Any]]] = []
    changed = False
    ok = True
    for raw in raw_paths:
        path = existing(raw, cwd)
        if path is None:
            notes.append(f"{raw}: not found")
            ok = False
            continue
        name = path.name
        size_bytes = path.stat().st_size
        if size_bytes > max_bytes:
            notes.append(f"{name}: too large ({size_bytes // (1024 * 1024)}MB, limit {max_bytes // (1024 * 1024)}MB)")
            ok = False
            continue
        part = image_part(path.read_bytes())
        if not part:
            notes.append(f"{name}: not a png/jpg/gif/webp image")
            ok = False
            continue
        payload = str(part["image_url"])
        dims = image_size(payload)
        chosen = _see_detail(path, dims, detail)
        where = f"{dims['w']}x{dims['h']}" if dims.get("w") else "size unknown"
        if payload in by_payload and (info_only or by_payload[payload][2] == chosen):
            state = f"in context at {by_payload[payload][2]}" if info_only else "already in context"
            notes.append(f"{name}: {where}, {state}")
            continue
        if info_only:
            seq = _see_sequence(path)
            est = "~85tok" if chosen == "low" else f"~{IMAGE_TOKENS_EST}tok"
            state = "newer version of an in-context image" if name in by_label else "new"
            notes.append(f"{name}: {where}, {size_bytes // 1024}KB, {state}, detail {chosen} ({est})"
                         + (f", sequence of {seq}" if seq else ""))
            continue
        if payload in by_payload:                     # same bytes, a different detail asked for: upgrade in place
            i, j, _ = by_payload[payload]
            _see_set_detail(items[i]["content"][j], chosen)
            by_payload[payload] = (i, j, chosen)
            changed = True
            notes.append(f"{name}: in context at {chosen}")
            continue
        part["detail"] = chosen
        target = by_label.get(name)
        if target is not None and any(isinstance(o, dict) and image_payload(o).startswith("data:")
                                      for o in items[target]["content"]):
            kept: list[dict[str, Any]] = []
            placed = False
            for old in items[target]["content"]:
                if isinstance(old, dict) and image_payload(old).startswith("data:"):
                    if not placed:
                        kept.append(part)
                        placed = True
                else:
                    kept.append(old)
            items[target]["content"] = kept
            by_payload[payload] = (target, kept.index(part), chosen)
            changed = True
            notes.append(f"{name}: updated in context at {chosen}")
            continue
        by_payload[payload] = (len(items), -1, chosen)
        pending.append((name, part))
        changed = True
        notes.append(f"{name}: in context at {chosen}")
    if pending:
        label = "; ".join(name for name, _ in pending)[:400]
        # A plain text part, not input_text: strict Chat gateways refuse the Responses spelling, and every
        # provider conversion accepts "text" (Responses and Anthropic both translate it; Chat sends it as-is).
        items.append({"role": "user", "content": [{"type": "text", "text": label}, *[p for _, p in pending]]})
    if changed:
        write_json(transcript_path, doc)
    return "; ".join(notes), ok


def clipboard_image() -> bytes | None:
    """The image on the clipboard as PNG bytes, or None. macOS reads it with osascript (PNG, or TIFF converted with
    sips); Linux with wl-paste on Wayland or xclip on X11; Windows with PowerShell."""
    try:
        if sys.platform == "win32":
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "clip.png")
                # The path goes in by the environment: no quoting of a profile folder's name inside the script.
                script = ("Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
                          "$image = [System.Windows.Forms.Clipboard]::GetImage(); "
                          "if ($image) { $image.Save($env:FREEHAND_CLIP_PNG, "
                          "[System.Drawing.Imaging.ImageFormat]::Png) }")
                subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
                               capture_output=True, timeout=15, env={**os.environ, "FREEHAND_CLIP_PNG": path},
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return (Path(path).read_bytes() or None) if os.path.exists(path) else None
        if sys.platform == "darwin":
            with tempfile.TemporaryDirectory() as tmp:
                for cls, name in (("PNGf", "clip.png"), ("TIFF", "clip.tiff")):
                    path = os.path.join(tmp, name)
                    script = (f'set f to (open for access POSIX file "{path}" with write permission)\n'
                              f'try\nwrite (the clipboard as «class {cls}») to f\nend try\nclose access f')
                    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)
                    if os.path.getsize(path) if os.path.exists(path) else 0:
                        if cls == "TIFF":
                            png = os.path.join(tmp, "clip.png")
                            subprocess.run(["sips", "-s", "format", "png", path, "--out", png], capture_output=True,
                                           timeout=10)
                            path = png
                        data = Path(path).read_bytes()
                        return data or None
            return None
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            types = subprocess.run(["wl-paste", "--list-types"], capture_output=True, text=True, timeout=5).stdout
            if "image/png" in types.split():
                return subprocess.run(["wl-paste", "--type", "image/png"], capture_output=True, timeout=5).stdout or None
        if shutil.which("xclip"):
            targets = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"], capture_output=True,
                                     text=True, timeout=5).stdout
            if "image/png" in targets.split():
                return subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"], capture_output=True,
                                      timeout=5).stdout or None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def image_path(text: str, cwd: Path) -> Path | None:
    """The image file that *text* names, when the whole text is one path (a file dragged into the terminal)."""
    raw = text.strip()
    quoted = len(raw) > 1 and raw[0] == raw[-1] and raw[0] in "'\""
    if quoted:
        raw = raw[1:-1]
    if "\n" in raw or not re.search(r"\.(png|jpe?g|gif|webp)$", raw, re.I):
        return None
    return _image_file(raw, cwd, shell_escaped=not quoted)


def run_shell(command: str, cwd: Path, max_chars: int = 40000,
              started: Any = None, output: list[bytes] | None = None) -> tuple[int, str]:
    """Run the person's own `!command` in their shell environment. Returns (exit code, output, middle-truncated).
    *started* is given the process, so that it can be stopped (the page's Esc); it runs in a group of its own, so
    stopping it stops what it started too. *output* gets the output as it comes, for the screen to show it live."""
    bash = osutil.find_bash()
    if bash is None and osutil.WINDOWS:
        return 127, f"bash: {osutil.NO_BASH}"
    env = osutil.bash_env(dict(os.environ))
    proc = osutil.popen(osutil.bash_argv(bash or "bash", command, env), cwd=cwd, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
    if started:
        started(proc)
    chunks = output if output is not None else []
    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            chunks.append(chunk)
        proc.wait()
    except BaseException:                         # Ctrl-C in the terminal: the command goes with it
        stop_shell(proc)
        raise
    return proc.returncode, truncate_middle(b"".join(chunks).decode("utf-8", "replace"), max_chars, None)


def shown_so_far(chunks: list[bytes], limit: int = 200_000) -> str:
    """The end of what a running command has written, as text, for its live tail: a line a progress bar redraws
    with carriage returns as it now stands."""
    text = b"".join(chunks[-200:])[-limit:].decode("utf-8", "replace").replace("\r\n", "\n")
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n"))


def stop_shell(proc: Any) -> None:
    import signal
    proc.stopped_by_person = True                 # Windows ends it with exit code 1, which says nothing: see stopped()
    osutil.kill_tree(proc, signal.SIGTERM)
    try:
        proc.wait(2)
    except (OSError, subprocess.TimeoutExpired):
        osutil.kill_tree(proc)
    proc.wait()


def stopped(proc: Any) -> bool:
    """Whether the person's command ended because it was stopped: a signal on POSIX, stop_shell() on Windows."""
    return proc.returncode is not None and (proc.returncode < 0 or getattr(proc, "stopped_by_person", False))
