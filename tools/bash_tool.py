import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Optional

from langchain_core.tools import tool

DEFAULT_MAX_LINES = 500
DEFAULT_MAX_BYTES = 30 * 1024
_IS_WIN = sys.platform == "win32"


def create_bash_tool(cwd: str = ""):
    _cwd = cwd or os.getcwd()

    @tool
    def bash(command: str, timeout: int = 30) -> str:
        """Execute a bash command in the current working directory. Output is truncated to last 500 lines or 30KB.

        Args:
            command: Bash command to execute
            timeout: Timeout in seconds (default: 30)
        """
        env = os.environ.copy()
        cmd = command.strip()
        if _IS_WIN:
            env["PYTHONIOENCODING"] = "utf-8"
            if not cmd.lower().startswith("chcp"):
                cmd = f"chcp 65001 >nul 2>&1 && {cmd}"

        process = subprocess.Popen(
            cmd, shell=True, cwd=_cwd,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, start_new_session=not _IS_WIN,
        )
        stdout_chunks, stderr_chunks = [], []

        def drain(stream, chunks):
            while True:
                chunk = os.read(stream.fileno(), 4096)
                if not chunk:
                    break
                chunks.append(chunk)

        readers = [
            threading.Thread(target=drain, args=(process.stdout, stdout_chunks), daemon=True),
            threading.Thread(target=drain, args=(process.stderr, stderr_chunks), daemon=True),
        ]
        for r in readers:
            r.start()

        started = time.monotonic()
        try:
            while process.poll() is None:
                if time.monotonic() - started >= timeout:
                    _kill(process)
                    raise subprocess.TimeoutExpired(cmd, timeout)
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                _kill(process)
            process.wait()
            for r in readers:
                r.join(timeout=5)

        output = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        if stderr_chunks:
            output += "\n" + b"".join(stderr_chunks).decode("utf-8", errors="replace")

        total_bytes = len(output.encode("utf-8"))
        lines = output.split("\n")
        if len(lines) > DEFAULT_MAX_LINES or total_bytes > DEFAULT_MAX_BYTES:
            with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log", prefix="bash-") as f:
                f.write(output)
                temp_path = f.name
            truncated = "\n".join(lines[-DEFAULT_MAX_LINES:])
            if len(truncated.encode("utf-8")) > DEFAULT_MAX_BYTES:
                truncated = truncated.encode("utf-8")[-DEFAULT_MAX_BYTES:].decode("utf-8", errors="replace")
            output = truncated + f"\n\n[Full output: {temp_path}]"

        if process.returncode != 0:
            raise RuntimeError(f"Exit code {process.returncode}\n{output}")
        return output

    return bash


def _kill(process):
    if _IS_WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, timeout=5)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except Exception:
            process.kill()
