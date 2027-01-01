"""Drive the studio in a private terminal with deterministic graphics replies."""

import fcntl
import json
import os
from pathlib import Path
import pty
import signal
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time

DA = b"\033[c"
STATUS = b"\033[5n"
ENTER = b"\033[?1049h"
LEAVE = b"\033[?1049l"
FRAME = b"\033[?2026l"


def window(fd, rows, cols):
    size = struct.pack("HHHH", rows, cols, cols * 6, rows * 12)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, size)


def capabilities(backend):
    common = b"\033[6;12;6t\033[?2026;2$y"
    if backend == "kitty":
        return common + b"\033_Gi=101;OK\033\\\033_Gi=105;OK\033\\"
    return common + b"\033[?1;0;256S\033[?2;0;1600;1200S"


def answer(fd, pending, probes, frames, backend):
    while STATUS in pending:
        pending = pending.replace(STATUS, b"", 1)
        os.write(fd, b"\033[0n")
    while DA in pending:
        packet, pending = pending.split(DA, 1)
        if probes == 0:
            os.write(fd, capabilities(backend))
        probes += 1
        os.write(fd, b"\033[?1;2;4c" if backend == "sixel" else b"\033[?1;2c")
        if FRAME in packet and LEAVE not in packet:
            frames += 1
            if frames == 1:
                os.write(fd, b" ")
            elif frames == 2:
                window(fd, 28, 90)
            elif frames == 4:
                os.write(fd, b"q")
    return pending[-4096:], probes, frames


def play(child, fd, backend):
    pending = b""
    entered = restored = False
    probes = frames = 0
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if not select.select([fd], [], [], 0.2)[0]:
            if child.poll() is not None:
                return entered and restored
            continue
        data = os.read(fd, 65536)
        if not data:
            child.wait(timeout=5)
            return entered and restored
        pending += data
        entered |= ENTER in pending
        restored |= LEAVE in pending
        pending, probes, frames = answer(fd, pending, probes, frames, backend)
    raise TimeoutError(f"{backend} after {probes} requests and {frames} frames")


def run_in_terminal(args):
    # Keep the session leader alive until the terminal settings have been checked.
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    original = termios.tcgetattr(0)
    result = subprocess.run(args, check=False)
    if termios.tcgetattr(0) != original:
        raise RuntimeError("The player changed the terminal settings")
    return result.returncode


def run_player(args, backend, root, expected):
    master, slave = pty.openpty()
    try:
        window(slave, 26, 84)
        env = dict(os.environ, TERM="xterm-256color", HOME=str(root),
                   ATUIN_UPDATE_CHECK="false", ATUIN_AUTO_SYNC="false",
                   ATUIN_DAEMON__SOCKET_PATH=str(root / "d.sock"),
                   ATUIN_HOME=str(root), ATUIN_CONFIG_DIR=str(root))
        for name in ("TMUX", "TMUX_PANE", "SSH_TTY", "SSH_CONNECTION", "ZELLIJ"):
            env.pop(name, None)
        command = [sys.executable, __file__, "--session", *args]
        with subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, env=env,
                              start_new_session=True) as child:
            try:
                restored = play(child, master, backend)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
        if child.returncode != expected:
            raise RuntimeError(f"{backend} returned {child.returncode}")
        if not restored:
            raise RuntimeError(f"{backend} did not restore the terminal")
    finally:
        os.close(master)
        os.close(slave)


def verify(studio, film, backend, report):
    args = [studio, "demo", film, "--software", "--fps", "10",
            "--backend", backend, "--report", report]
    run_player(args, backend, report.parent, 4)
    stats = json.loads(report.read_text())
    if stats["reason"] != "Quit" or not stats["backend"].startswith(backend):
        raise RuntimeError(stats)
    if stats["frames_sent"] < 4 or stats["fence_timeouts"]:
        raise RuntimeError(stats)
    print(backend, stats["frames_sent"], "frames, terminal restored")


if __name__ == "__main__":
    if sys.argv[1] == "--session":
        sys.exit(run_in_terminal(sys.argv[2:]))
    with tempfile.TemporaryDirectory() as directory:
        for protocol in ("kitty", "sixel"):
            if sys.argv[1] == "--cli":
                run_player([sys.argv[2], "wrapped", "--mode", "gfx", "--demo", "typical"],
                           protocol, Path(directory), 0)
                print(protocol, "wrapped CLI restored the terminal")
            else:
                verify(sys.argv[1], sys.argv[2], protocol, Path(directory) / f"{protocol}.json")
