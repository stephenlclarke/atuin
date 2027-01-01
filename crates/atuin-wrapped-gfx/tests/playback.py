"""Drive the studio in a private terminal with deterministic graphics replies."""

import fcntl
import json
import os
from pathlib import Path
import pty
import re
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


def answer(fd, pending, probes, frames, backend, exercise):
    if exercise and b"Make your terminal" in pending:
        exercise["notice"] = True
        window(fd, 28, 90)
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
            if exercise:
                if frames == 1:
                    window(fd, 18, 60)
                elif exercise["notice"]:
                    exercise["resumed"] += 1
                    if exercise["resumed"] == 1:
                        os.write(fd, b"\x1b[C")
                    if exercise["resumed"] == 3:
                        os.write(fd, b"q")
            elif frames == 1:
                os.write(fd, b" ")
            elif frames == 2:
                window(fd, 28, 90)
            elif frames == 4:
                os.write(fd, b"q")
    return pending[-4096:], probes, frames


def play(child, fd, backend, exercise):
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
        if exercise and backend == "kitty":
            chunk = exercise["partial"] + data
            for match in re.finditer(rb"\x1b_G[^;]*?\bi=(\d+)[^;]*;", chunk):
                image = match.group(1)
                if int(image) > 1000:
                    os.write(fd, b"\x1b_Gi=" + image + b";OK\x1b\\")
            start = chunk.rfind(b"\x1b")
            exercise["partial"] = chunk[start:] if start >= 0 and b";" not in chunk[start:] else b""
        pending += data
        entered |= ENTER in pending
        restored |= LEAVE in pending
        pending, probes, frames = answer(fd, pending, probes, frames, backend, exercise)
    raise TimeoutError(f"{backend} after {probes} requests and {frames} frames")


def probe_tmux(child, fd):
    pending = b""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if not select.select([fd], [], [], 0.2)[0]:
            if child.poll() is not None:
                break
            continue
        data = os.read(fd, 65536)
        if not data:
            child.wait(timeout=5)
            break
        pending += data
        while DA in pending:
            packet, pending = pending.split(DA, 1)
            if b"\033Ptmux;" in packet:
                os.write(fd, b"\033P>|kitty(0.40.0)\033\\\033_Gi=111;OK\033\\\033_Gi=113;OK\033\\\033[6;12;6t")
            elif b"\033[>0q" in packet:
                os.write(fd, b"\033P>|tmux 3.5\033\\\033[6;12;6t")
            os.write(fd, b"\033[?1;2c")
        while STATUS in pending:
            pending = pending.replace(STATUS, b"", 1)
            os.write(fd, b"\033[0n")
    if child.poll() is None:
        raise TimeoutError("No tmux probe result")
    start = pending.index(b"{")
    result = json.loads(pending[start:])["terminal"]
    if not result["ready"] or result["route"] != "tmux" or not result["backend"].startswith("kitty"):
        raise RuntimeError(result)
    return True


def run_in_terminal(args):
    # Keep the session leader alive until the terminal settings have been checked.
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    original = termios.tcgetattr(0)
    result = subprocess.run(args, check=False)
    if termios.tcgetattr(0) != original:
        raise RuntimeError("The player changed the terminal settings")
    return result.returncode


def run_player(args, backend, root, expected, exercise=None):
    master, slave = pty.openpty()
    try:
        window(slave, 26, 84)
        env = dict(os.environ, TERM="xterm-256color", HOME=str(root),
                   ATUIN_UPDATE_CHECK="false", ATUIN_AUTO_SYNC="false",
                   ATUIN_DAEMON__SOCKET_PATH=str(root / "d.sock"),
                   ATUIN_HOME=str(root), ATUIN_CONFIG_DIR=str(root))
        for name in ("TMUX", "TMUX_PANE", "SSH_TTY", "SSH_CONNECTION", "ZELLIJ"):
            env.pop(name, None)
        if backend == "tmux":
            tmux = root / "tmux"
            tmux.write_text('#!/bin/sh\n[ "$1" = display-message ] && [ "$4" = %5 ] || exit 1\necho "1|RGB"\n')
            tmux.chmod(0o700)
            env.update(PATH=str(root), TMUX_PANE="%5")
        command = [sys.executable, __file__, "--session", *args]
        with subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, env=env,
                              start_new_session=True) as child:
            try:
                if backend == "tmux":
                    restored = probe_tmux(child, master)
                else:
                    restored = play(child, master, backend, exercise)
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
    args = [studio, "demo", film, "--fps", "10",
            "--backend", backend, "--report", report]
    if sys.platform != "darwin":
        args.append("--software")
    exercise = {"notice": False, "resumed": 0, "partial": b""}
    if backend == "kitty":
        args += ["--acks", "all"]
    run_player(args, backend, report.parent, 4, exercise)
    if not exercise["notice"] or exercise["resumed"] < 3:
        raise RuntimeError("Playback did not resume after the size warning")
    stats = json.loads(report.read_text())
    if backend == "kitty" and not stats["kitty_oks"]:
        raise RuntimeError("The player did not receive the Kitty acknowledgement")
    if stats["reason"] != "Quit" or not stats["backend"].startswith(backend):
        raise RuntimeError(stats)
    if stats["frames_sent"] < 4 or stats["fence_timeouts"]:
        raise RuntimeError(stats)
    print(backend, stats["frames_sent"], "frames, terminal restored")


if __name__ == "__main__":
    if sys.argv[1] == "--session":
        sys.exit(run_in_terminal(sys.argv[2:]))
    with tempfile.TemporaryDirectory() as directory:
        if sys.argv[1] != "--cli":
            run_player([sys.argv[1], "probe"], "tmux", Path(directory), 0)
        for protocol in ("kitty", "sixel"):
            if sys.argv[1] == "--cli":
                run_player([sys.argv[2], "wrapped", "--mode", "gfx", "--demo", "typical"],
                           protocol, Path(directory), 0)
                print(protocol, "wrapped CLI restored the terminal")
            else:
                verify(sys.argv[1], sys.argv[2], protocol, Path(directory) / f"{protocol}.json")
