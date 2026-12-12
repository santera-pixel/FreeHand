"""A live MCP process can close stdout before exiting; report it as a transport error."""
from __future__ import annotations

import os
import sys
import time

import pytest

from freehand import mcp


def test_a_server_that_closes_stdout_without_exiting_reports_an_mcp_error():
    if os.name == "nt":
        pytest.skip("on Windows the child closing fd 1 does not close the parent's read handle: EOF arrives only when "
                    "the process exits (measured 5.03 s for a child that closed fd 1 at 0 s and exited at 5 s), so "
                    "'closed its output' cannot be told apart from 'stopped'")
    transport = mcp.Stdio({"command": sys.executable, "args": ["-c", "import os,time; os.close(1); time.sleep(15)"]})
    try:
        with pytest.raises(mcp.McpError, match="closed.*output"):
            transport.receive(1)
        assert transport.proc.poll() is None
    finally:
        transport.proc.terminate()
        transport.close()


def test_a_server_that_closes_stdout_fails_subsequent_receives_immediately():
    transport = mcp.Stdio({"command": sys.executable, "args": ["-c", "import os,time; os.close(1); time.sleep(15)"]})
    try:
        with pytest.raises(mcp.McpError, match="closed.*output"):
            transport.receive(5)
        started = time.monotonic()
        with pytest.raises(mcp.McpError, match="closed.*output"):
            transport.receive(5)
        assert time.monotonic() - started < 1.0
        transport.proc.terminate()
        transport.proc.wait(3)
        with pytest.raises(mcp.McpError, match="stopped"):
            transport.receive(1)
    finally:
        transport.proc.terminate()
        transport.close()
