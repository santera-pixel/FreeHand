"""Freehand: an agent harness that leaves the decisions to the model."""

import os
from typing import Any

__version__ = "0.1.6"

# Freehand runs without a console of its own on Windows (pythonw), so a console program started any way other than
# with CREATE_NO_WINDOW - git, taskkill, an editor - flashes a black window for as long as it runs. osutil.popen
# passes the flag itself; this gives the bare subprocess calls the same default. A caller that asks for its own
# console or a detached process keeps it.
if os.name == "nt":
    import subprocess as _subprocess

    _CREATE_NO_WINDOW = 0x08000000
    _OWN_CONSOLE = 0x00000010 | 0x00000008  # CREATE_NEW_CONSOLE | DETACHED_PROCESS
    _popen = _subprocess.Popen

    class _HiddenPopen(_popen):  # a real class: asyncio.windows_utils subclasses subprocess.Popen
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            flags = kwargs.get("creationflags", args[13] if len(args) > 13 else 0)
            if not flags & _OWN_CONSOLE:
                flags |= _CREATE_NO_WINDOW
                if len(args) > 13:
                    args = (*args[:13], flags, *args[14:])
                else:
                    kwargs["creationflags"] = flags
            super().__init__(*args, **kwargs)

    _HiddenPopen.__name__ = "Popen"
    _HiddenPopen.__qualname__ = "Popen"
    _HiddenPopen.__module__ = "subprocess"
    _subprocess.Popen = _HiddenPopen  # type: ignore[misc]
