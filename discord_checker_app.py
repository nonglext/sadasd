import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, filedialog
import requests
from requests.adapters import HTTPAdapter
import random
import threading
import time
import string
import json
import os
import sys
import queue
import re
import itertools
from datetime import datetime
from typing import List, Dict, Optional, Set
from urllib3.util.retry import Retry
from discord_webhook import DiscordWebhook, DiscordEmbed

try:
    import ctypes

    if sys.platform == "win32":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

CONFIG_FILE = "config.json"
MATCH_FILE = "available.txt"
CHECK_ENDPOINT = "https://discord.com/api/v9/unique-username/username-attempt-unauthed"

# Design tokens (dark desktop UI)
C_APP = "#1e1f22"
C_PANEL = "#2b2d31"
C_PANEL_DEEP = "#232428"
C_INPUT = "#1e1f22"
C_BORDER = "#3f4147"
C_BORDER_SOFT = "#2e3035"
C_TEXT = "#f2f3f5"
C_TEXT_DIM = "#b5bac1"
C_TEXT_MUTED = "#949ba4"
C_ACCENT = "#5865f2"
C_ACCENT_DIM = "#4752c4"
C_ACCENT_GLOW = "#7289da"
C_GREEN = "#248046"
C_GREEN_HOVER = "#1a6338"
C_RED = "#da373c"
C_RED_HOVER = "#bc2d32"
C_SUCCESS = "#3ba55d"
C_WARN = "#f0b232"
C_TILE = "#232428"
C_TILE_ON = "#3c4288"
C_LOG_BG = "#111214"

FF = "Segoe UI"
FONT_HERO = (FF, 21, "bold")
FONT_HERO_SUB = (FF, 11)
FONT_SECTION = (FF, 9, "bold")
FONT_LABEL = (FF, 10, "bold")
FONT_BODY = (FF, 10)
FONT_SMALL = (FF, 9)
FONT_BTN = (FF, 11, "bold")
FONT_BTN_SM = (FF, 10, "bold")
FONT_STAT = (FF, 34, "bold")
FONT_STAT_CAP = (FF, 9)
FONT_MONO = ("Consolas", 10)
FONT_FOOT = (FF, 8)
FONT_CONSOLE = ("Consolas", 9)
CONSOLE_MAX_LINES = 800


class _StreamTee:
    """Send each line to the UI console queue; optionally mirror a real stream."""

    def __init__(self, enqueue_fn, real_stream):
        self._enqueue = enqueue_fn
        self._real = real_stream
        self._buf = ""

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        if self._real is not None:
            try:
                self._real.write(s)
            except Exception:
                pass
        if not s:
            return 0
        self._buf += s
        while "\n" in self._buf:
            line, _, self._buf = self._buf.partition("\n")
            if line.strip():
                self._enqueue(line)
        return len(s)

    def flush(self):
        if self._buf.strip():
            self._enqueue(self._buf.rstrip())
            self._buf = ""
        if self._real is not None:
            try:
                self._real.flush()
            except Exception:
                pass

    @property
    def encoding(self):
        return getattr(self._real, "encoding", None) or "utf-8"


class UsernameCheckerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Username Checker")
        self.root.geometry("980x860")
        self.root.minsize(820, 760)
        self.root.configure(bg=C_APP)

        self.running = False
        self._stop_event = threading.Event()   # per-run stop token
        self._stop_event.set()                 # starts in "stopped" state
        self.total_checked = 0
        self._adaptive_lock = threading.Lock()
        self._adaptive_extra_delay = 0.0
        self.webhook_url = tk.StringVar()
        self.delay = tk.DoubleVar(value=0.0)
        self._taken_webhook_buffer = []
        self._taken_buffer_lock = threading.Lock()
        self.TAKEN_WEBHOOK_BATCH = 1
        self._fail_streak = 0
        self._mode_tiles = {}
        self._mode_tile_labels = {}
        self._mode_cache = "3l"
        self._delay_seconds = 0.0
        self._num_threads = 2
        self._session_pool_cap = 16
        self.results_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.check_threads = []
        
        # Proxy & Thread Settings
        self.proxies = []
        self._proxy_cycle = None
        self.threads_var = tk.StringVar(value="5")
        self.proxy_info = tk.StringVar(value="Proxies: 0 loaded")
        self._ui_q = queue.Queue()
        self.words_3 = []
        self.words_4 = []
        self.words_5 = []
        self.proxies = []
        self.proxy_index = 0
        self._proxy_lock = threading.Lock()
        self.has_ipv6 = False

        self._orig_stdout = None
        self._orig_stderr = None
        self._setup_styles()
        self.setup_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.load_config()
        self.load_all()
        self._schedule_ui_poll()

    def _setup_styles(self):
        self.style = ttk.Style()
        self.style.theme_use("clam")

        self.style.configure("App.TFrame", background=C_APP)
        self.style.configure(
            "Dark.Vertical.TScrollbar",
            background=C_PANEL,
            troughcolor=C_APP,
            borderwidth=0,
            arrowsize=14,
            width=11,
        )
        self.style.map(
            "Dark.Vertical.TScrollbar",
            background=[("pressed", C_BORDER), ("active", C_BORDER)],
            arrowcolor=[("disabled", C_TEXT_MUTED), ("pressed", C_TEXT), ("active", C_TEXT_DIM)],
        )
        self.style.configure("DC.TNotebook", background=C_APP, borderwidth=0)
        self.style.configure(
            "DC.TNotebook.Tab",
            background=C_PANEL_DEEP,
            foreground=C_TEXT_MUTED,
            padding=[14, 8],
            focuscolor="",
        )
        self.style.map(
            "DC.TNotebook.Tab",
            background=[("selected", C_PANEL)],
            foreground=[("selected", C_TEXT)],
        )

    def _surface_card(self, parent, title, subtitle=None, **pack_kw):
        """Elevated panel: outer rim + inner surface."""
        wrap = tk.Frame(parent, bg=C_BORDER_SOFT, padx=1, pady=1)
        wrap.pack(fill="both", expand=False, **pack_kw)
        inner = tk.Frame(wrap, bg=C_PANEL, highlightthickness=0)
        inner.pack(fill="both", expand=True)
        head = tk.Frame(inner, bg=C_PANEL)
        head.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(
            head,
            text=title,
            bg=C_PANEL,
            fg=C_TEXT,
            font=FONT_SECTION,
            anchor="w",
        ).pack(side="left")
        if subtitle:
            tk.Label(
                head,
                text=subtitle,
                bg=C_PANEL,
                fg=C_TEXT_MUTED,
                font=FONT_SMALL,
                anchor="e",
            ).pack(side="right")
        body = tk.Frame(inner, bg=C_PANEL)
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        return body

    def _btn(self, parent, text, command, kind="accent", width=None):
        palette = {
            "accent": (C_ACCENT, C_ACCENT_DIM, "#ffffff"),
            "success": (C_GREEN, C_GREEN_HOVER, "#ffffff"),
            "danger": (C_RED, C_RED_HOVER, "#ffffff"),
            "ghost": (C_BORDER, C_PANEL_DEEP, C_TEXT),
        }
        bg, hover, fg = palette.get(kind, palette["accent"])
        b = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            font=FONT_BTN_SM if kind == "ghost" else FONT_BTN,
            relief="flat",
            cursor="hand2",
            padx=18,
            pady=10,
            borderwidth=0,
            highlightthickness=0,
        )
        if width:
            b.configure(width=width)
        self._bind_hover(b, bg, hover)
        return b

    def _entry(self, parent, variable=None, show=None, mono=False):
        e = tk.Entry(
            parent,
            textvariable=variable,
            show=show,
            bg=C_INPUT,
            fg=C_TEXT,
            insertbackground=C_ACCENT_GLOW,
            relief="flat",
            font=FONT_MONO if mono else FONT_BODY,
            highlightthickness=2,
            highlightbackground=C_BORDER,
            highlightcolor=C_ACCENT,
        )
        return e

    def _sync_mode_tiles(self):
        cur = self.scan_mode.get()
        for val, tile in self._mode_tiles.items():
            on = val == cur
            bg = C_TILE_ON if on else C_TILE
            title_fg = "#ffffff" if on else C_TEXT
            sub_fg = "#e8eafd" if on else C_TEXT_MUTED
            border = C_ACCENT if on else C_BORDER
            tile.configure(bg=bg, highlightbackground=border)
            for inner in tile.winfo_children():
                if isinstance(inner, tk.Frame):
                    inner.configure(bg=bg)
            l1, l2 = self._mode_tile_labels.get(val, (None, None))
            if l1 is not None:
                l1.configure(bg=bg, fg=title_fg)
            if l2 is not None:
                l2.configure(bg=bg, fg=sub_fg)

    def _pick_mode(self, value):
        self.scan_mode.set(value)
        self._mode_cache = value
        self._sync_mode_tiles()

    def _mode_tile(self, parent, row, col, title, sub, value):
        tile = tk.Frame(
            parent,
            bg=C_TILE,
            highlightthickness=2,
            highlightbackground=C_BORDER,
            cursor="hand2",
        )
        tile.grid(row=row, column=col, sticky="nsew", padx=5, pady=5)

        def activate(_event=None):
            self._pick_mode(value)

        inner = tk.Frame(tile, bg=C_TILE, cursor="hand2")
        inner.pack(fill="both", expand=True, padx=12, pady=12)
        l1 = tk.Label(inner, text=title, bg=C_TILE, fg=C_TEXT, font=FONT_LABEL, anchor="w")
        l1.pack(anchor="w")
        l2 = tk.Label(inner, text=sub, bg=C_TILE, fg=C_TEXT_MUTED, font=FONT_SMALL, anchor="w")
        l2.pack(anchor="w", pady=(2, 0))

        for w in (tile, inner, l1, l2):
            w.bind("<Button-1>", activate)

        self._mode_tiles[value] = tile
        self._mode_tile_labels[value] = (l1, l2)
        return tile

    def setup_ui(self):
        header = tk.Frame(self.root, bg=C_APP)
        header.pack(fill="x", side="top")
        top_line = tk.Frame(header, bg=C_ACCENT, height=2)
        top_line.pack(fill="x")
        top_line.pack_propagate(False)
        head_row = tk.Frame(header, bg=C_PANEL)
        head_row.pack(fill="x")
        stripe = tk.Frame(head_row, bg=C_ACCENT, width=4)
        stripe.pack(side="left", fill="y")
        stripe.pack_propagate(False)
        head_text = tk.Frame(head_row, bg=C_PANEL)
        head_text.pack(side="left", fill="both", expand=True, padx=20, pady=16)
        tk.Label(
            head_text,
            text="Username Checker",
            bg=C_PANEL,
            fg=C_TEXT,
            font=FONT_HERO,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            head_text,
            text="Look up free usernames and send hits to your webhook.",
            bg=C_PANEL,
            fg=C_TEXT_MUTED,
            font=FONT_HERO_SUB,
            anchor="w",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        body = tk.Frame(self.root, bg=C_APP)
        body.pack(fill="both", expand=True)

        main = tk.Frame(body, bg=C_APP)
        main.pack(fill="both", expand=True, padx=22, pady=18)

        top = tk.Frame(main, bg=C_APP)
        top.pack(fill="both", expand=True)
        left = tk.Frame(top, bg=C_APP)
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))
        right = tk.Frame(top, bg=C_APP)
        right.pack(side="right", fill="both", padx=(12, 0))
        # NOTE: do not use pack_propagate(False) with only width set — Tk clips children (no visible Start button).
        self._start_buttons = []

        # —— Webhook & Network Settings
        wbody = self._surface_card(left, "NETWORK & WEBHOOK", "Settings", pady=(0, 14))
        tk.Label(wbody, text="Webhook URL", bg=C_PANEL, fg=C_TEXT_MUTED, font=FONT_LABEL).pack(anchor="w")
        self.webhook_entry = self._entry(wbody, self.webhook_url, mono=True)
        self.webhook_entry.pack(fill="x", pady=(8, 8), ipady=10, ipadx=10)
        
        tk.Label(wbody, text="Proxies (Paste here, one per line)", bg=C_PANEL, fg=C_TEXT_MUTED, font=FONT_LABEL).pack(anchor="w")
        self.proxy_text = tk.Text(wbody, bg=C_INPUT, fg=C_TEXT, font=FONT_MONO, height=5, relief="flat", highlightthickness=2, highlightbackground=C_BORDER, highlightcolor=C_ACCENT)
        self.proxy_text.pack(fill="x", pady=(4, 12), padx=1)
        
        net_row = tk.Frame(wbody, bg=C_PANEL)
        net_row.pack(fill="x", pady=(0, 12))
        tk.Label(net_row, text="Workers / Threads:", bg=C_PANEL, fg=C_TEXT_MUTED, font=FONT_LABEL).pack(side="left")
        thread_entry = self._entry(net_row, self.threads_var)
        thread_entry.configure(width=5)
        thread_entry.pack(side="left", padx=10, ipady=5)
        
        tk.Label(wbody, textvariable=self.proxy_info, bg=C_PANEL, fg=C_TEXT_MUTED, font=FONT_SMALL).pack(anchor="w")

        # —— Console (Moved to fill the gap)
        log_shell = tk.Frame(left, bg=C_BORDER_SOFT, padx=1, pady=1)
        log_shell.pack(fill="both", expand=True, pady=(20, 0))
        log_wrap = tk.Frame(log_shell, bg=C_PANEL)
        log_wrap.pack(fill="both", expand=True)

        ch = tk.Frame(log_wrap, bg=C_PANEL)
        ch.pack(fill="x", padx=12, pady=(12, 8))
        tk.Label(
            ch,
            text="CONSOLE",
            bg=C_PANEL,
            fg=C_TEXT_MUTED,
            font=FONT_SECTION,
            anchor="w",
        ).pack(side="left")
        self._btn(ch, "Clear", self._clear_console, "ghost").pack(side="right")

        con_rim = tk.Frame(log_wrap, bg=C_BORDER, padx=1, pady=1)
        con_rim.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        con_inner = tk.Frame(con_rim, bg="#0c0c0e")
        con_inner.pack(fill="both", expand=True)
        self.console_text = tk.Text(
            con_inner,
            state="disabled",
            bg="#0c0c0e",
            fg="#c9d1d9",
            font=FONT_CONSOLE,
            relief="flat",
            padx=16,
            pady=14,
            wrap="word",
            highlightthickness=0,
            borderwidth=0,
        )
        self.console_text.pack(side="left", fill="both", expand=True)

        for tag, color in [
            ("info", C_TEXT_DIM),
            ("success", C_SUCCESS),
            ("fail", C_RED),
            ("error", C_RED),
            ("warn", C_WARN),
            ("muted", "#6d7278"),
        ]:
            self.console_text.tag_configure(tag, foreground=color)



        # —— Scan modes
        mbody = self._surface_card(right, "SCAN MODE", "Pick one", pady=(0, 14))
        self.scan_mode = tk.StringVar(value="3l")
        grid = tk.Frame(mbody, bg=C_PANEL)
        grid.pack(fill="both", expand=True)
        for c in range(2):
            grid.columnconfigure(c, weight=1, uniform="m")
        modes = [
            (0, 0, "Random", "3 characters", "3l"),
            (0, 1, "Random", "4 characters", "4l"),
            (1, 0, "Random", "5 characters", "5l"),
            (1, 1, "Words", "3 letters", "3w"),
            (2, 0, "Words", "4 letters", "4w"),
        ]
        for r, c, t1, t2, val in modes:
            self._mode_tile(grid, r, c, t1, t2, val)

        # —— Primary action + stats
        act_card = tk.Frame(right, bg=C_BORDER_SOFT, padx=1, pady=1)
        act_card.pack(fill="x", pady=(14, 0))
        act_inner = tk.Frame(act_card, bg=C_PANEL)
        act_inner.pack(fill="x", padx=16, pady=16)

        self.start_btn = tk.Button(
            act_inner,
            text="Start",
            command=self.toggle_check,
            bg=C_GREEN,
            fg="#ffffff",
            activebackground=C_GREEN_HOVER,
            activeforeground="#ffffff",
            font=FONT_BTN,
            relief="flat",
            cursor="hand2",
            pady=14,
            borderwidth=0,
            highlightthickness=0,
        )
        self.start_btn.pack(fill="x")
        self._bind_hover(self.start_btn, C_GREEN, C_GREEN_HOVER)
        self._start_buttons.append(self.start_btn)

        stat_box = tk.Frame(act_inner, bg=C_PANEL)
        stat_box.pack(fill="x", pady=(14, 0))
        tk.Label(stat_box, text="SESSION TOTAL", bg=C_PANEL, fg=C_TEXT_MUTED, font=FONT_STAT_CAP).pack(anchor="w")
        self.stat_num = tk.Label(stat_box, text="0", bg=C_PANEL, fg=C_ACCENT_GLOW, font=FONT_STAT, anchor="w")
        self.stat_num.pack(anchor="w", pady=(2, 0))
        self.stats_label = tk.Label(stat_box, text="Idle - ready to start", bg=C_PANEL, fg=C_TEXT_DIM, font=FONT_SMALL)
        self.stats_label.pack(anchor="w", pady=(6, 0))

        # —— Start / Stop (full width — always visible above the log)
        action_bar = tk.Frame(main, bg=C_BORDER_SOFT, padx=1, pady=1)
        action_bar.pack(fill="x", pady=(16, 0))
        action_inner = tk.Frame(action_bar, bg=C_PANEL)
        action_inner.pack(fill="x", padx=12, pady=12)
        tk.Label(
            action_inner,
            text="Run checks",
            bg=C_PANEL,
            fg=C_TEXT_MUTED,
            font=FONT_SECTION,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))
        self.start_btn_bar = tk.Button(
            action_inner,
            text="Start",
            command=self.toggle_check,
            bg=C_GREEN,
            fg="#ffffff",
            activebackground=C_GREEN_HOVER,
            activeforeground="#ffffff",
            font=(FF, 13, "bold"),
            relief="flat",
            cursor="hand2",
            pady=16,
            borderwidth=0,
            highlightthickness=0,
        )
        self.start_btn_bar.pack(fill="x")
        self._bind_hover(self.start_btn_bar, C_GREEN, C_GREEN_HOVER)
        self._start_buttons.append(self.start_btn_bar)

        # Moving these to after the UI setup
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        _out = getattr(sys, "__stdout__", None) or self._orig_stdout
        _err = getattr(sys, "__stderr__", None) or self._orig_stderr
        sys.stdout = _StreamTee(self._enqueue_console_line, _out)
        sys.stderr = _StreamTee(
            lambda ln: self._enqueue_console_line(ln, stderr=True),
            _err,
        )
        print("Console ready.")

        foot = tk.Frame(self.root, bg=C_PANEL, height=36)
        foot.pack(fill="x", side="bottom")
        foot.pack_propagate(False)
        tk.Label(
            foot,
            text="Username Checker   |   Activity / Console tabs are part of this window",
            bg=C_PANEL,
            fg=C_TEXT_MUTED,
            font=FONT_FOOT,
        ).pack(side="left", padx=20, pady=10)

    def _bind_hover(self, btn, normal, active):
        btn._hover_normal = normal
        btn._hover_active = active

        def enter(_):
            if str(btn.cget("state")) != "disabled":
                btn.configure(bg=btn._hover_active)

        def leave(_):
            if str(btn.cget("state")) != "disabled":
                btn.configure(bg=btn._hover_normal)

        btn.unbind("<Enter>")
        btn.unbind("<Leave>")
        btn.bind("<Enter>", enter)
        btn.bind("<Leave>", leave)

    def _set_running_ui(self, running: bool):
        for btn in getattr(self, "_start_buttons", ()):
            if running:
                btn.configure(
                    text="Stop",
                    bg=C_RED,
                    activebackground=C_RED_HOVER,
                )
                btn._hover_normal = C_RED
                btn._hover_active = C_RED_HOVER
            else:
                btn.configure(
                    text="Start",
                    bg=C_GREEN,
                    activebackground=C_GREEN_HOVER,
                )
                btn._hover_normal = C_GREEN
                btn._hover_active = C_GREEN_HOVER
        if running:
            self.stats_label.config(text="Running")
        else:
            self.stats_label.config(text="Stopped")

    def log(self, text, type="info"):
        ts = time.strftime("%H:%M:%S")
        tag = type if type in ("success", "fail", "error", "warn", "muted") else "info"
        formatted = f"[{ts}] {text}"
        self._append_console(formatted, tag=tag)

    def _schedule_ui_poll(self):
        self._poll_ui_queue()

    def _poll_ui_queue(self):
        try:
            for _ in range(250):
                try:
                    item = self._ui_q.get_nowait()
                except queue.Empty:
                    break
                
                try:
                    if item[0] == "log":
                        self.log(item[1], item[2])
                    elif item[0] == "console":
                        self._append_console(item[1])
                    elif item[0] == "result":
                        self._handle_check_result(item[1], item[2])
                except Exception as e:
                    # Don't let a single callback crash the loop
                    self._append_console(f"UI Callback Error: {e}")

        except tk.TclError:
            return
        try:
            self.root.after(16, self._poll_ui_queue)
        except tk.TclError:
            pass

    def _enqueue_console_line(self, line, stderr=False):
        try:
            if stderr:
                line = "[stderr] " + line
            self._ui_q.put(("console", line))
        except Exception:
            pass

    def console_write(self, line: str, stderr: bool = False):
        """Thread-safe: append one line to the in-app Console tab."""
        self._enqueue_console_line(str(line).rstrip("\r\n"), stderr=stderr)

    def _sleep_interruptible(self, seconds: float, stop_event: threading.Event = None):
        """Honor Stop quickly. Uses per-run stop_event if provided, else falls back to self.running."""
        if seconds <= 0:
            return
        end = time.time() + float(seconds)
        while time.time() < end:
            if stop_event is not None:
                if stop_event.is_set():
                    break
            elif not self.running:
                break
            remaining = end - time.time()
            if remaining <= 0:
                break
            time.sleep(min(0.2, remaining))

    def _append_console(self, text, tag=None):
        self.console_text.config(state="normal")
        if tag:
            self.console_text.insert("end", text + "\n", tag)
        else:
            self.console_text.insert("end", text + "\n")
        
        try:
            last = int(str(self.console_text.index("end-1c")).split(".")[0])
            if last > CONSOLE_MAX_LINES:
                cut = last - CONSOLE_MAX_LINES
                self.console_text.delete("1.0", f"{cut}.0")
        except (ValueError, tk.TclError):
            pass
        self.console_text.see("end")
        self.console_text.config(state="disabled")

    def _clear_console(self):
        self.console_text.config(state="normal")
        self.console_text.delete("1.0", "end")
        self.console_text.config(state="disabled")

    def _on_close(self):
        self.running = False
        try:
            self.save_config()
        except:
            pass
        try:
            if self._orig_stdout is not None:
                sys.stdout = self._orig_stdout
            if self._orig_stderr is not None:
                sys.stderr = self._orig_stderr
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _log_async(self, text, type="info"):
        """Thread-safe: worker must never call self.log or Tk vars directly."""
        try:
            self._ui_q.put(("log", text, type))
        except Exception:
            pass

    def fetch_wordlists(self):
        def _fetch():
            try:
                s = requests.Session()
                s.mount("https://", HTTPAdapter(max_retries=Retry(total=2, backoff_factor=0.2)))
                res = s.get(
                    "https://raw.githubusercontent.com/dwyl/english-words/master/words_alpha.txt",
                    timeout=20,
                )
                if res.status_code == 200:
                    all_words = res.text.splitlines()
                    self.words_3 = [w.lower() for w in all_words if len(w) == 3]
                    self.words_4 = [w.lower() for w in all_words if len(w) == 4]
                    self.words_5 = [w.lower() for w in all_words if len(w) == 5]
                    self._log_async(f"Word lists loaded ({len(self.words_5):,} five-letter words).", "success")
            except Exception as e:
                self._log_async(f"Word list download failed: {e}", "warn")

        threading.Thread(target=_fetch, daemon=True).start()

    def save_config(self):
        config = {
            "webhook": self.webhook_url.get().strip(),
            "delay": self.delay.get(),
            "threads": self.threads_var.get(),
            "mode": self.scan_mode.get(),
        }
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
            
        try:
            p_text = self.proxy_text.get("1.0", "end-1c").strip()
            if p_text and not p_text.startswith("# List proxies"):
                with open("proxy.txt", "w") as f:
                    f.write(p_text + "\n")
            with open("webhook.txt", "w") as f:
                f.write(self.webhook_url.get().strip() + "\n")
        except AttributeError:
            pass
        except Exception:
            pass
            
        self.log("Settings auto-saved.", "success")

    def load_config(self):
        if not os.path.exists(CONFIG_FILE):
            self._sync_mode_tiles()
            self._mode_cache = self.scan_mode.get()
            return
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
        except Exception:
            self._sync_mode_tiles()
            self._mode_cache = self.scan_mode.get()
            return

        wh = (config.get("webhook") or "").strip()
        if not wh:
            for x in config.get("webhooks") or []:
                if isinstance(x, str) and x.strip():
                    wh = x.strip()
                    break
        self.webhook_url.set(wh)

        d = config.get("delay", 0.0)
        try:
            self.delay.set(float(d))
        except (TypeError, ValueError):
            self.delay.set(0.0)

        t = config.get("threads", "10")
        self.threads_var.set(str(t))

        m = config.get("mode", "3l")
        self.scan_mode.set(m)
        self._mode_cache = m
        self._sync_mode_tiles()

    def load_proxies(self):
        proxy_file = "proxy.txt"
        if os.path.exists(proxy_file):
            try:
                with open(proxy_file, "r") as f:
                    content = f.read()
                    lines = [line.strip() for line in content.splitlines() if not line.startswith("#") and line.strip()]
                    self.proxies = lines
                try:
                    self.proxy_text.delete("1.0", "end")
                    self.proxy_text.insert("end", content)
                except AttributeError:
                    pass
                if self.proxies:
                    self.log(f"Loaded {len(self.proxies)} proxies. Ready for high-speed.", "success")
                else:
                    self.log("proxy.txt is empty. High-speed disabled.", "warn")
            except Exception as e:
                self.log(f"Error loading proxies: {e}", "error")
        else:
            with open(proxy_file, "w") as f:
                f.write("# List proxies here (ip:port or user:pass@ip:port)\n")
            self.log("Created proxy.txt. Add proxies for best results.", "info")

    def load_webhook(self):
        webhook_file = "webhook.txt"
        if os.path.exists(webhook_file):
            try:
                with open(webhook_file, "r") as f:
                    url = f.read().strip()
                if url and not url.startswith("#"):
                    self.webhook_url.set(url)
                    self.log("Loaded webhook from webhook.txt", "success")
                else:
                    self.log("webhook.txt is empty", "warn")
            except Exception as e:
                self.log(f"Error loading webhook: {e}", "error")
        else:
            with open(webhook_file, "w") as f:
                f.write("# Put your webhook URL below:\nhttps://discord.com/api/webhooks/...\n")
            self.log("Created webhook.txt. Add your URL and click Load again.", "info")

    def load_all(self):
        self.load_proxies()
        self.load_webhook()
        self.fetch_wordlists()

    def _get_next_proxy(self):
        if not self.proxies:
            return None
        with self._proxy_lock:
            proxy = self.proxies[self.proxy_index]
            self.proxy_index = (self.proxy_index + 1) % len(self.proxies)
        
        if "://" not in proxy:
            return {"http": f"http://{proxy}", "https": f"http://{proxy}"}
        return {"http": proxy, "https": proxy}

    def _get_worker_session(self, local_store, force_new=False):
        """Each call gets the session stored in the per-thread local_store dict."""
        s = local_store.get("session")
        if s is None or force_new:
            if s: 
                try: s.close()
                except: pass
            
            s = requests.Session()
            # Increase connection pool for better concurrency
            adapter = HTTPAdapter(pool_connections=64, pool_maxsize=64, max_retries=0)
            s.mount("https://", adapter)
            s.mount("http://", adapter)

            s.headers.clear()
            s.headers.update({
                "User-Agent": "C", # Minimal UA
                "Content-Type": "application/json",
                "Accept-Encoding": "gzip, deflate"
            })
            s.trust_env = False
            local_store["session"] = s
            local_store["proxy"] = None
        return s

    def _close_worker_session(self, local_store):
        s = local_store.pop("session", None)
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def _parse_retry_after(self, r: requests.Response) -> float:
        ra = 1.5
        h = r.headers.get("Retry-After") or r.headers.get("retry-after")
        if h:
            try:
                ra = max(ra, float(h))
            except ValueError:
                pass
        try:
            j = r.json()
            if isinstance(j, dict) and "retry_after" in j:
                ra = max(ra, float(j["retry_after"]))
        except Exception:
            pass
        return min(max(ra, 0.5), 120.0)

    def _normalize_taken(self, data: dict):
        taken = data.get("taken")
        if taken is None:
            return None
        if isinstance(taken, str):
            tl = taken.lower()
            if tl in ("false", "0", "no"):
                taken = False
            elif tl in ("true", "1", "yes"):
                taken = True
            else:
                return None
        if taken in (True, False):
            return taken
        if taken in (0, 1):
            return bool(taken)
        return None

    def check_username(self, username, local_store, stop_event):
        """Infinite retry loop with proxy rotation on failure."""
        payload = {"username": username}
        attempt = 0

        while not stop_event.is_set():
            attempt += 1
            proxy = self._get_next_proxy()
            # Reuse session if proxy hasn't changed to save data/handshakes
            force_new = False
            if proxy != local_store.get("proxy"):
                force_new = True
                local_store["proxy"] = proxy

            session = self._get_worker_session(local_store, force_new=force_new)
            
            try:
                r = session.post(
                    CHECK_ENDPOINT,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                    proxies=proxy,
                    timeout=8,
                )
            except Exception:
                # Proxy connection failed, try another one
                continue

            if r.status_code == 200:
                try:
                    data = r.json()
                    taken = self._normalize_taken(data)
                    if taken is not None:
                        return not taken
                except:
                    pass
                continue

            if r.status_code == 429:
                # IMMEDIATELY ROTATE: Do not wait 120s.
                if not self.proxies:
                    # Fallback if user forgot to add proxies
                    wait_s = self._parse_retry_after(r)
                    self._sleep_interruptible(wait_s, stop_event)
                continue

            if r.status_code in (401, 403, 409):
                if attempt > 10: return "error"
                continue

            if attempt > 15: return None
            continue

        if stop_event.is_set():
            return None
        self._fail_streak += 1
        return None

    def _post_webhook(self, target, payload):
        try:
            resp = requests.post(target, json=payload, timeout=20)
            ok = resp.status_code in (200, 204)
            return ok, resp.status_code, (resp.text or "")[:200]
        except Exception as e:
            return False, None, str(e)

    def _webhook_target(self):
        u = self.webhook_url.get().strip()
        return u if u else None

    def send_to_webhook(self, username):
        target = self._webhook_target()
        if not target:
            return
        data = {
            "embeds": [
                {
                    "title": "Username available",
                    "description": f"`{username}` appears **available**.",
                    "color": 5763719,
                    "fields": [
                        {"name": "Username", "value": f"`{username}`", "inline": True},
                        {"name": "Status", "value": "Available", "inline": True},
                    ],
                }
            ]
        }
        ok, code, detail = self._post_webhook(target, data)
        if ok:
            self._log_async(f"Webhook sent: `{username}`", "success")
        elif code not in (None, 204):
            self._log_async(f"Webhook returned HTTP {code}", "muted")

    def flush_taken_webhook_batch(self, force=False):
        target = self._webhook_target()
        if not target:
            return
        with self._taken_buffer_lock:
            if not self._taken_webhook_buffer:
                return
            if not force and len(self._taken_webhook_buffer) < self.TAKEN_WEBHOOK_BATCH:
                return
            batch = self._taken_webhook_buffer[:]
            self._taken_webhook_buffer.clear()

        lines = "\n".join(f"`{u}`" for u in batch[:80])
        if len(batch) > 80:
            lines += f"\n... +{len(batch) - 80} more"

        data = {
            "embeds": [
                {
                    "title": "Taken (batch)",
                    "description": lines[:4000],
                    "color": 15548997,
                    "fields": [{"name": "Count", "value": str(len(batch)), "inline": True}],
                }
            ]
        }
        ok, _, _ = self._post_webhook(target, data)
        if ok:
            self._log_async(f"Webhook: taken batch x{len(batch)}", "muted")

    def queue_taken_webhook(self, username):
        with self._taken_buffer_lock:
            self._taken_webhook_buffer.append(username)
        self.flush_taken_webhook_batch(force=False)

    def log_match(self, username):
        try:
            with open(MATCH_FILE, "a", encoding="utf-8") as f:
                f.write(f"{username}\n")
        except OSError:
            pass

    def _pick_username(self):
        chars = string.ascii_lowercase + string.digits
        mode = self._mode_cache
        
        if mode == "3l":
            return "".join(random.choices(chars, k=3))
        if mode == "4l":
            return "".join(random.choices(chars, k=4))
        if mode == "5l":
            return "".join(random.choices(chars, k=5))
        
        if mode == "3w":
            wlist = self.words_3 if self.words_3 else []
            return random.choice(wlist) if wlist else "".join(random.choices(chars, k=3))
        if mode == "4w":
            wlist = self.words_4 if self.words_4 else []
            return random.choice(wlist) if wlist else "".join(random.choices(chars, k=4))
            
        return "".join(random.choices(chars, k=4))

    def _handle_check_result(self, user, res):
        """Runs on UI thread only (via _poll_ui_queue)."""
        self.total_checked += 1
        self.stat_num.config(text=f"{self.total_checked:,}")
        if res is True:
            self.log(f"AVAILABLE: `{user}`", "success")
            print(f"[+] AVAILABLE: {user}")
            # Webhook is now dispatched immediately from the worker thread for maximum speed
            threading.Thread(target=self.log_match, args=(user,), daemon=True).start()
        elif res is False:
            self.log(f"TAKEN: `{user}`", "info")
            # Send taken to webhook immediately (batch size 1)
            threading.Thread(target=self.queue_taken_webhook, args=(user,), daemon=True).start()
        elif res == "error":
            self.log(
                f"Could not confirm `{user}` after many retries (HTTP 401/403/409 or block). "
                "Lower threads or raise delay.",
                "warn",
            )
            print(f"[?] GIVE_UP: {user}")

    def worker_loop(self, thread_id, stop_event):
        """Single worker thread loop."""
        local_store = {}
        print(f"[*] Thread-{thread_id} started.")
        try:
            while not stop_event.is_set():
                try:
                    user = self._pick_username()
                    if not user:
                        continue
                    
                    # Debug print to show movement
                    print(f"[Thread-{thread_id}] Checking: {user}")

                    res = self.check_username(user, local_store, stop_event)
                    if res is None:
                        continue
                    if stop_event.is_set():
                        break
                    if res is True:
                        # Send webhook immediately from worker thread to bypass UI queue latency
                        threading.Thread(target=self.send_to_webhook, args=(user,), daemon=True).start()
                    
                    self._ui_q.put(("result", user, res))
                except Exception as e:
                    self._close_worker_session(local_store)
                    self._log_async(f"Thread-{thread_id} Error: {e}", "error")
                    print(f"[!] Thread-{thread_id} Error: {e}")
                    self._sleep_interruptible(1.0, stop_event)

                with self._adaptive_lock:
                    extra = self._adaptive_extra_delay
                pause = self._delay_seconds + extra
                if pause > 0:
                    self._sleep_interruptible(pause, stop_event)
        except Exception as e:
            self._log_async(f"Thread-{thread_id} CRITICAL EXIT: {e}", "error")
            print(f"[!!] Thread-{thread_id} CRITICAL EXIT: {e}")
        finally:
            self._close_worker_session(local_store)
            print(f"[*] Thread-{thread_id} stopped.")

    def worker(self, stop_event):
        """Manager thread: spawns workers and waits for them to finish."""
        self._log_async(f"Starting {self._num_threads} worker threads...", "success")
        print(f"[*] Starting {self._num_threads} workers...")
        self._log_async("Scanning... check console below for live results.", "info")

        threads = []
        for i in range(self._num_threads):
            t = threading.Thread(target=self.worker_loop, args=(i, stop_event), daemon=True)
            t.start()
            threads.append(t)
            time.sleep(0.1) # stagger thread start to maintain order

        for t in threads:
            t.join()

        print("[*] All worker threads finished.")
        self._log_async("All worker threads finished.", "info")
        # If the run completed naturally (source exhausted), reset UI
        if not stop_event.is_set():
            try:
                self._ui_q.put(("log", "Run complete.", "success"))
            except Exception:
                pass

    def toggle_check(self):
        if not self.running:
            self.save_config()
            self.load_proxies()
            self.running = True
            self.total_checked = 0
            self._fail_streak = 0
            with self._adaptive_lock:
                self._adaptive_extra_delay = 0.0
            self.stat_num.config(text="0")

            # Snapshot current UI settings
            self._mode_cache = self.scan_mode.get()
            try:
                self.delay.get() # ensure it can be read
                self._delay_seconds = max(0.0, float(self.delay.get()))
            except (TypeError, ValueError, tk.TclError):
                self._delay_seconds = 0.0
            
            try:
                self._num_threads = int(self.threads_var.get())
                if self._num_threads < 1: self._num_threads = 1
                if self._num_threads > 10000: self._num_threads = 10000
            except (ValueError, TypeError):
                self._num_threads = 5
            
            self._session_pool_cap = max(64, self._num_threads + 5)
            self._stop_event = threading.Event()

            self._set_running_ui(True)
            self.log(f"Started ({self._num_threads} threads, mode={self._mode_cache}, delay={self._delay_seconds}s).", "success")
            
            # Start the manager thread
            threading.Thread(target=self.worker, args=(self._stop_event,), daemon=True).start()
        else:
            self.running = False
            self._stop_event.set()   # signal all workers for this run to stop
            self._set_running_ui(False)
            self.log("Stopped.", "info")
            # Flush webhook batch off the UI thread to avoid blocking
            threading.Thread(target=self.flush_taken_webhook_batch, kwargs={"force": True}, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    app = UsernameCheckerApp(root)
    root.mainloop()
