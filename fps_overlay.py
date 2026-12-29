"""A small Windows FPS overlay backed by PresentMon frame-present events."""

from __future__ import annotations

import argparse
import csv
import ctypes
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict, deque
from ctypes import wintypes
from dataclasses import dataclass

import tkinter as tk
from tkinter import messagebox


POLL_INTERVAL_MS = 100
FPS_WINDOW_SECONDS = 1.0


@dataclass(frozen=True)
class FrameEvent:
    swap_chain: str
    frame_time: float
    arrival_time: float


def find_presentmon(override: str | None) -> str:
    if override:
        executable = Path(override).expanduser()
        if executable.is_file():
            return str(executable.resolve())
        raise FileNotFoundError(f"PresentMon executable not found: {executable}")

    beside_script = Path(__file__).resolve().with_name("PresentMon.exe")
    if beside_script.is_file():
        return str(beside_script)

    executable = shutil.which("PresentMon.exe")
    if executable:
        return executable
    raise FileNotFoundError(
        "PresentMon.exe not found. Put it beside fps_overlay.py or pass --presentmon."
    )


def read_presentmon(
    executable: str,
    process_name: str,
    events: queue.Queue[tuple[str, FrameEvent | str]],
    stop: threading.Event,
) -> None:
    command = [
        executable,
        "--process_name",
        process_name,
        "--output_stdout",
        "--no_console_stats",
        "--exclude_dropped",
    ]
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8-sig",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        events.put(("error", f"Could not start PresentMon: {exc}"))
        return

    stderr_lines: deque[str] = deque(maxlen=30)

    def drain_stderr() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            stderr_lines.append(line.rstrip())

    stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
    stderr_thread.start()

    saw_header = False
    try:
        assert process.stdout is not None
        rows = csv.reader(process.stdout)
        header: list[str] | None = None
        for row in rows:
            if stop.is_set():
                break
            if not row:
                continue
            if header is None:
                cleaned = [column.strip().lstrip("\ufeff") for column in row]
                if "Application" not in cleaned:
                    continue
                header = cleaned
                saw_header = True
                continue
            if len(row) != len(header):
                continue

            values = dict(zip(header, row))
            app = Path(values.get("Application", "").strip()).name.casefold()
            if app != process_name.casefold():
                continue

            try:
                frame_time = float(values["CPUStartTime"])
            except (KeyError, ValueError):
                frame_time = time.monotonic()
            swap_chain = values.get("SwapChainAddress", "main") or "main"
            events.put(
                ("frame", FrameEvent(swap_chain, frame_time, time.monotonic()))
            )
    except (OSError, csv.Error) as exc:
        if not stop.is_set():
            events.put(("error", f"Could not read PresentMon output: {exc}"))
    finally:
        if stop.is_set() and process.poll() is None:
            process.terminate()
        try:
            return_code = process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            return_code = process.wait()
        stderr_thread.join(timeout=1)

    if stop.is_set():
        return

    detail = "\n".join(stderr_lines).strip()
    if not saw_header:
        message = "PresentMon did not return frame data."
        if detail:
            message += f"\n\n{detail}"
        events.put(("error", message))
    elif return_code != 0:
        message = f"PresentMon exited with code {return_code}."
        if detail:
            message += f"\n\n{detail}"
        events.put(("error", message))
    else:
        events.put(("error", "PresentMon stopped unexpectedly."))


def set_overlay_styles(window: tk.Tk) -> None:
    hwnd = window.winfo_id()
    user32 = ctypes.windll.user32
    get_window_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_window_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_window_long.restype = ctypes.c_ssize_t
    set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_window_long.restype = ctypes.c_ssize_t

    ex_style = get_window_long(hwnd, -20)
    ex_style |= 0x00000020 | 0x00000080 | 0x00080000 | 0x08000000
    set_window_long(hwnd, -20, ex_style)
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Show a game's PresentMon FPS in a click-through top-right overlay."
    )
    parser.add_argument(
        "process",
        help="game executable name, such as game.exe (do not include its path)",
    )
    parser.add_argument(
        "--presentmon",
        help="path to PresentMon.exe (default: beside this script or on PATH)",
    )
    args = parser.parse_args()

    if os.name != "nt":
        print("This overlay only runs on Windows.", file=sys.stderr)
        return 2

    process_name = Path(args.process).name
    if not process_name.casefold().endswith(".exe"):
        process_name += ".exe"
    try:
        executable = find_presentmon(args.presentmon)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 2

    events: queue.Queue[tuple[str, FrameEvent | str]] = queue.Queue()
    stop = threading.Event()
    reader = threading.Thread(
        target=read_presentmon,
        args=(executable, process_name, events, stop),
        daemon=True,
    )
    reader.start()

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.88)
    root.configure(background="#15191f")
    label = tk.Label(
        root,
        text=f"{process_name}: waiting...",
        font=("Segoe UI", 18, "bold"),
        fg="white",
        bg="#15191f",
        padx=14,
        pady=8,
    )
    label.pack()
    root.update_idletasks()
    root.geometry(f"+{root.winfo_screenwidth() - root.winfo_reqwidth() - 16}+16")
    root.after_idle(lambda: set_overlay_styles(root))

    frames: dict[str, deque[float]] = defaultdict(deque)
    last_frame_wall_time: float | None = None
    latest_frame_time: float | None = None
    hotkey_was_down = False
    user32 = ctypes.windll.user32

    def close() -> None:
        stop.set()
        root.destroy()

    def poll() -> None:
        nonlocal last_frame_wall_time, latest_frame_time, hotkey_was_down
        try:
            while True:
                kind, payload = events.get_nowait()
                if kind == "frame" and isinstance(payload, FrameEvent):
                    samples = frames[payload.swap_chain]
                    samples.append(payload.frame_time)
                    latest_frame_time = max(
                        latest_frame_time or payload.frame_time, payload.frame_time
                    )
                    last_frame_wall_time = payload.arrival_time
                elif kind == "error" and isinstance(payload, str):
                    messagebox.showerror("FPS overlay", payload, parent=root)
                    close()
                    return
        except queue.Empty:
            pass

        control_down = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
        shift_down = bool(user32.GetAsyncKeyState(0x10) & 0x8000)
        f12_down = bool(user32.GetAsyncKeyState(0x7B) & 0x8000)
        hotkey_down = control_down and shift_down and f12_down
        if hotkey_down and not hotkey_was_down:
            close()
            return
        hotkey_was_down = hotkey_down

        if latest_frame_time is None:
            label.configure(text=f"{process_name}: waiting...")
        elif last_frame_wall_time is not None and time.monotonic() - last_frame_wall_time > 1.0:
            label.configure(text=f"{process_name}: 0 FPS")
        else:
            cutoff = latest_frame_time - FPS_WINDOW_SECONDS
            fps = 0
            for samples in frames.values():
                while samples and samples[0] < cutoff:
                    samples.popleft()
                fps = max(fps, len(samples))
            label.configure(text=f"{process_name}: {fps} FPS")

        root.after(POLL_INTERVAL_MS, poll)

    root.after(POLL_INTERVAL_MS, poll)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        close()
    finally:
        stop.set()
        if reader.is_alive():
            reader.join(timeout=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
