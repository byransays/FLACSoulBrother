"""The app window: pick folders, set the batch size and match threshold, then
start. After each batch the run pauses until you click Continue."""

import queue
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from flacsoulbrother import __version__, settings_store, updater
from flacsoulbrother import progress as prog
from flacsoulbrother.library import resolve_folder, resolve_output_folder
from flacsoulbrother.soulseek import (
    DEFAULT_TIME_LIMIT, TIME_LIMIT_CHOICES, bundled_dir, bundled_executable, describe_time_limit,
    parse_time_limit,
)
from flacsoulbrother.workflow import (
    BATCH_CHOICES, DEFAULT_BATCH, DEFAULT_THRESHOLD, RETRY_THRESHOLD, SKIP_LOG, THRESHOLD_CHOICES, Run, Settings,
    make_downloader,
)

APP_NAME = "FLAC Soul Brother"
SAVED_FIELDS = ("library", "output", "mode", "batch_size", "threshold", "write_log",
                "sockseek", "sockseek_args", "username", "password", "remember_password",
                "skip_file", "retry_threshold", "check_updates", "time_limit",
                "show_settings", "show_advanced")

# Colours taken from the icon: deep navy, dark blue cards, a brighter blue accent.
BG = "#0b1430"
CARD = "#132350"
FIELD = "#0e1a3d"
BORDER = "#24376b"
TEXT = "#e8eeff"
MUTED = "#93a5d6"
ACCENT = "#3d7bff"
ACCENT_HOVER = "#5a90ff"
ACCENT_DOWN = "#2d63d6"
GOOD = "#4cc38a"
WARN = "#f0b44c"
BAD = "#ef6b6b"

STAT_TILES = (
    ("done", "Upgraded", GOOD),
    ("skipped", "Skipped", WARN),
    ("missing", "Not found", BAD),
    ("left", "Still to do", MUTED),
)


def _base_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


class App:
    def __init__(self, root: tk.Tk, downloader_factory=make_downloader, settings_file=None,
                 update_checker=updater.check_for_update):
        self.root = root
        self.update_checker = update_checker  # None turns update checks off (tests)
        self.update = None
        self.prepared = None  # a downloaded update waiting to be swapped in
        self.install_root = updater.install_root()
        self.settings_file = settings_file
        self.downloader_factory = downloader_factory
        self.messages = queue.Queue()
        self.continue_event = threading.Event()
        self.stop_requested = False
        self.worker = None
        self.run = None
        self.downloader = None

        root.title(APP_NAME)
        root.configure(bg=BG)
        root.minsize(760, 720)
        self._set_window_icon()
        self._setup_style()

        self.library = tk.StringVar()
        self.mode = tk.StringVar(value="root")
        self.output = tk.StringVar()
        self.batch_size = tk.StringVar(value=str(DEFAULT_BATCH))
        self.threshold = tk.StringVar(value=f"{DEFAULT_THRESHOLD}%")
        self.time_limit = tk.StringVar(value=describe_time_limit(DEFAULT_TIME_LIMIT))
        self.write_log = tk.BooleanVar(value=True)
        self.sockseek = tk.StringVar()
        self.sockseek_args = tk.StringVar()
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.remember_password = tk.BooleanVar(value=False)
        self.skip_file = tk.StringVar()
        self.retry_threshold = tk.StringVar(value=f"{RETRY_THRESHOLD}%")
        self.check_updates = tk.BooleanVar(value=True)
        self.show_settings = tk.BooleanVar(value=True)  # Options and login shown or folded away
        self.settings_summary = tk.StringVar()
        self.show_advanced = tk.BooleanVar(value=False)  # Retry skipped + sockseek settings
        self.update_text = tk.StringVar()
        self.status = tk.StringVar(value="Choose your folders, then click Start.")
        self.current = tk.StringVar(value="")
        self.stats = {key: tk.StringVar(value="0") for key, _, _ in STAT_TILES}
        self._load_saved()

        menubar = tk.Menu(root)
        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Check for updates…",
                              command=lambda: self.check_for_update(manual=True))
        help_menu.add_checkbutton(label="Check for updates when the app opens",
                                  variable=self.check_updates, command=self._save)
        help_menu.add_separator()
        help_menu.add_command(label="About and licenses", command=self.show_about)
        menubar.add_cascade(label="Help", menu=help_menu)
        root.config(menu=menubar)

        outer = ttk.Frame(root, style="App.TFrame", padding=(20, 14, 20, 16))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)

        self._build_header(outer).grid(row=0, column=0, sticky="ew", pady=(0, 12))

        self._build_folders(outer).grid(row=1, column=0, sticky="ew")

        self._build_settings_section(outer).grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self._build_advanced(outer).grid(row=3, column=0, sticky="ew", pady=(2, 0))
        self._build_controls(outer).grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self._build_progress(outer).grid(row=5, column=0, sticky="nsew", pady=(12, 0))
        outer.rowconfigure(5, weight=1)

        self.root.after(100, self._drain)
        updater.clean_leftovers(self.install_root)  # the old copy from the last update
        problem = updater.last_update_problem() if self.install_root else None
        if problem:
            self.root.after(300, lambda: messagebox.showwarning(
                APP_NAME, f"The last update didn't install: {problem}\n\n"
                "You're still on the version you had. You can try again, or download "
                "it from the releases page."))
        if self.check_updates.get():
            self.root.after(1500, self.check_for_update)

    # ---------------------------------------------------------------- styling

    def _setup_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        families = set(tkfont.families(self.root))
        base = next((f for f in ("Segoe UI", "SF Pro Text", "Helvetica Neue", "Inter",
                                 "Cantarell", "DejaVu Sans") if f in families),
                    tkfont.nametofont("TkDefaultFont").actual("family"))
        mono = next((f for f in ("Cascadia Mono", "Menlo", "Consolas", "DejaVu Sans Mono")
                     if f in families), tkfont.nametofont("TkFixedFont").actual("family"))
        self.fonts = {
            "base": (base, 10), "small": (base, 9), "bold": (base, 10, "bold"),
            "title": (base, 20, "bold"), "card": (base, 11, "bold"),
            "stat": (base, 20, "bold"), "button": (base, 11, "bold"), "mono": (mono, 9),
        }
        # Named fonts change every widget's default without overriding ttk style fonts.
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont"):
            tkfont.nametofont(name).configure(family=base, size=10)
        # dropdown lists of the comboboxes
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

        style.configure(".", background=BG, foreground=TEXT, font=self.fonts["base"],
                        bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                        troughcolor=FIELD, focuscolor=ACCENT, selectbackground=ACCENT)
        style.configure("App.TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=CARD, foreground=TEXT)
        style.configure("App.TLabel", background=BG, foreground=TEXT)
        style.configure("Title.TLabel", background=BG, foreground=TEXT, font=self.fonts["title"])
        style.configure("Tagline.TLabel", background=BG, foreground=MUTED)
        style.configure("CardTitle.TLabel", background=CARD, foreground=TEXT, font=self.fonts["card"])
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=self.fonts["small"])
        style.configure("Status.TLabel", background=CARD, foreground=TEXT, font=self.fonts["bold"])
        style.configure("Current.TLabel", background=CARD, foreground=MUTED)
        style.configure("StatValue.TLabel", background=FIELD, font=self.fonts["stat"])
        style.configure("StatName.TLabel", background=FIELD, foreground=MUTED, font=self.fonts["small"])
        style.configure("Stat.TFrame", background=FIELD)

        style.configure("TEntry", fieldbackground=FIELD, foreground=TEXT, insertcolor=TEXT,
                        bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, padding=6)
        style.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)])
        style.configure("TCombobox", fieldbackground=FIELD, background=CARD, foreground=TEXT,
                        arrowcolor=TEXT, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                        padding=5)
        style.map("TCombobox",
                  fieldbackground=[("readonly", FIELD), ("disabled", CARD)],
                  foreground=[("disabled", MUTED)], arrowcolor=[("disabled", MUTED)],
                  selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
                  bordercolor=[("focus", ACCENT)])

        for name in ("TRadiobutton", "TCheckbutton"):
            style.configure(name, background=CARD, foreground=TEXT, indicatorbackground=FIELD,
                            indicatorforeground=ACCENT, upperbordercolor=BORDER,
                            lowerbordercolor=BORDER)
            style.map(name, background=[("active", CARD)], foreground=[("disabled", MUTED)],
                      indicatorbackground=[("selected", ACCENT), ("pressed", ACCENT_DOWN)],
                      indicatorforeground=[("selected", "#ffffff")])

        style.configure("TButton", background=FIELD, foreground=TEXT, bordercolor=BORDER,
                        lightcolor=FIELD, darkcolor=FIELD, padding=(10, 4), focuscolor=FIELD)
        style.map("TButton", background=[("disabled", CARD), ("pressed", FIELD), ("active", BORDER)],
                  foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                        bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT,
                        font=self.fonts["button"], padding=(22, 9), focuscolor=ACCENT)
        style.map("Accent.TButton",
                  background=[("disabled", BORDER), ("pressed", ACCENT_DOWN), ("active", ACCENT_HOVER)],
                  bordercolor=[("disabled", BORDER)], lightcolor=[("disabled", BORDER)],
                  darkcolor=[("disabled", BORDER)], foreground=[("disabled", MUTED)])
        style.configure("Big.TButton", font=self.fonts["button"], padding=(18, 9),
                        background=CARD, lightcolor=CARD, darkcolor=CARD)
        style.configure("Summary.TLabel", background=BG, foreground=MUTED)
        style.configure("Link.TButton", background=BG, foreground=MUTED, bordercolor=BG,
                        lightcolor=BG, darkcolor=BG, padding=(0, 2), focuscolor=BG, width=0)
        style.map("Link.TButton", background=[("active", BG), ("pressed", BG)],
                  foreground=[("active", TEXT)])

        style.configure("Update.TButton", background=ACCENT, foreground="#ffffff",
                        bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT,
                        font=self.fonts["bold"], padding=(16, 4), focuscolor=ACCENT)
        style.map("Update.TButton",
                  background=[("disabled", BORDER), ("pressed", ACCENT_DOWN), ("active", ACCENT_HOVER)],
                  foreground=[("disabled", MUTED)])
        style.configure("Muted.TButton", background=CARD, foreground=MUTED, bordercolor=CARD,
                        lightcolor=CARD, darkcolor=CARD, padding=(4, 2), focuscolor=CARD)
        style.map("Muted.TButton", background=[("active", CARD), ("pressed", CARD)],
                  foreground=[("active", TEXT)])
        style.configure("Horizontal.TProgressbar", troughcolor=FIELD, background=ACCENT,
                        bordercolor=FIELD, lightcolor=ACCENT, darkcolor=ACCENT, thickness=10)

        style.configure("Vertical.TScrollbar", background=CARD, troughcolor=FIELD,
                        bordercolor=FIELD, arrowcolor=MUTED, lightcolor=CARD, darkcolor=CARD)

    def _card(self, parent, title=None, subtitle=None):
        card = ttk.Frame(parent, style="Card.TFrame", padding=(16, 10, 16, 12))
        card.columnconfigure(1, weight=1)
        if title:
            ttk.Label(card, text=title, style="CardTitle.TLabel").grid(
                row=0, column=0, columnspan=3, sticky="w")
        if subtitle:
            ttk.Label(card, text=subtitle, style="Muted.TLabel").grid(
                row=1, column=0, columnspan=3, sticky="w", pady=(0, 6))
        return card

    # --------------------------------------------------------------- sections

    def _build_header(self, parent):
        wrap = ttk.Frame(parent, style="App.TFrame")
        header = ttk.Frame(wrap, style="App.TFrame")
        header.pack(side="top", fill="x")
        if getattr(self, "_logo", None):
            ttk.Label(header, image=self._logo, style="App.TLabel").pack(side="left", padx=(0, 12))
        text = ttk.Frame(header, style="App.TFrame")
        text.pack(side="left")
        ttk.Label(text, text=APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(text, text="Upgrade your mp3 library to FLAC from Soulseek. Your mp3s are never touched.",
                  style="Tagline.TLabel").pack(anchor="w")
        # Shown only when a newer version is out.
        self.update_banner = ttk.Frame(wrap, style="Card.TFrame", padding=(16, 8))
        ttk.Label(self.update_banner, textvariable=self.update_text, style="Status.TLabel").pack(
            side="left")
        self.update_button = ttk.Button(self.update_banner, text="Download", style="Update.TButton",
                                        command=self.download_update)
        self.update_button.pack(side="right")
        ttk.Button(self.update_banner, text="What's new", style="Muted.TButton",
                   command=self._open_release_page).pack(side="right", padx=(0, 10))
        return wrap

    def _build_folders(self, parent):
        card = self._card(parent, "Folders")
        self._folder_row(card, 1, "mp3 folder", self.library,
                         "Choose an album folder or a root folder of albums")
        modes = ttk.Frame(card, style="Card.TFrame")
        modes.grid(row=2, column=1, columnspan=2, sticky="w", padx=10, pady=(4, 0))
        self.mode_buttons = [
            ttk.Radiobutton(modes, text="Root folder (scan subfolders)", variable=self.mode,
                            value="root"),
            ttk.Radiobutton(modes, text="Single album", variable=self.mode, value="single"),
        ]
        for b in self.mode_buttons:
            b.pack(side="left", padx=(0, 14))
        self._folder_row(card, 3, "Output folder", self.output,
                         "Choose where to save the FLAC downloads")
        ttk.Label(card, text="FLAC files, the progress list and the skipped log go here.",
                  style="Muted.TLabel").grid(row=4, column=1, columnspan=2, sticky="w", pady=(2, 0))
        return card

    def _build_settings_section(self, parent):
        """Options and Soulseek login side by side, under a toggle that folds
        them into one summary line so the log gets the room."""
        wrap = ttk.Frame(parent, style="App.TFrame")
        wrap.columnconfigure(1, weight=1)
        self.settings_toggle = ttk.Button(wrap, style="Link.TButton",
                                          command=self._toggle_settings)
        self.settings_toggle.grid(row=0, column=0, sticky="w")
        self.settings_summary_label = ttk.Label(wrap, textvariable=self.settings_summary,
                                                style="Summary.TLabel")
        self.settings_summary_label.grid(row=0, column=1, sticky="w", padx=(4, 0))
        middle = ttk.Frame(wrap, style="App.TFrame")
        middle.columnconfigure(0, weight=2, uniform="mid")
        middle.columnconfigure(1, weight=3, uniform="mid")
        self._build_options(middle).grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self._build_login(middle).grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.settings_body = middle
        for var in (self.batch_size, self.threshold, self.time_limit, self.username,
                    self.password):
            var.trace_add("write", lambda *_: self._update_settings_summary())
        self._show_settings(self.show_settings.get())
        return wrap

    def _toggle_settings(self):
        self._show_settings(not self.show_settings.get())
        self._save()

    def _show_settings(self, show: bool):
        self.show_settings.set(show)
        if show:
            self.settings_body.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
            self.settings_toggle.configure(text="▾  Options and login")
            self.settings_summary_label.grid_remove()
        else:
            self.settings_body.grid_remove()
            self.settings_toggle.configure(text="▸  Options and login")
            self.settings_summary_label.grid()
        self._update_settings_summary()

    def _update_settings_summary(self):
        user = self.username.get().strip()
        login = f"signed in as {user}" if user and self.password.get() else "no login entered"
        limit = self.time_limit.get()
        self.settings_summary.set(
            f"{self.batch_size.get()} per batch · {self.threshold.get()} match · "
            + ("no time limit" if limit == "No limit" else f"{limit} limit")
            + f" · {login}")

    def _build_options(self, parent):
        card = self._card(parent, "Options")
        card.columnconfigure(1, weight=0)
        ttk.Label(card, text="Albums per batch").grid(row=1, column=0, sticky="w", pady=(8, 4))
        self.batch_box = ttk.Combobox(card, textvariable=self.batch_size, state="readonly",
                                      width=7, values=[str(n) for n in BATCH_CHOICES])
        self.batch_box.grid(row=1, column=1, sticky="w", padx=(10, 0), pady=(8, 4))
        ttk.Label(card, text="Match threshold").grid(row=2, column=0, sticky="w", pady=4)
        self.threshold_box = ttk.Combobox(card, textvariable=self.threshold, state="readonly",
                                          width=7, values=[f"{t}%" for t in THRESHOLD_CHOICES])
        self.threshold_box.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=4)
        ttk.Label(card, text="Time limit per album").grid(row=3, column=0, sticky="w", pady=4)
        self.time_limit_box = ttk.Combobox(
            card, textvariable=self.time_limit, state="readonly", width=7,
            values=[describe_time_limit(m) for m in TIME_LIMIT_CHOICES])
        self.time_limit_box.grid(row=3, column=1, sticky="w", padx=(10, 0), pady=4)
        self.log_check = ttk.Checkbutton(card, text=f'Write "{SKIP_LOG}"', variable=self.write_log)
        self.log_check.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(card, text="Pauses after each batch. Downloads that\nmatch below the threshold are skipped.\n"
                  "Slower albums are stopped and retried next run.",
                  style="Muted.TLabel", justify="left").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        return card

    def _build_login(self, parent):
        card = self._card(parent, "Soulseek login")
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="Username").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(card, textvariable=self.username).grid(
            row=1, column=1, sticky="ew", padx=(10, 0), pady=(8, 0))
        ttk.Label(card, text="Password").grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(card, textvariable=self.password, show="•").grid(
            row=2, column=1, sticky="ew", padx=(10, 0), pady=(8, 0))
        ttk.Checkbutton(card, text="Remember password", variable=self.remember_password).grid(
            row=3, column=1, sticky="w", padx=(10, 0), pady=(8, 0))
        ttk.Label(card, text="No account? Any new username and password signs you up.",
                  style="Muted.TLabel").grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        return card

    def _build_retry(self, parent):
        card = ttk.Frame(parent, style="Card.TFrame", padding=(16, 10, 16, 12))
        card.columnconfigure(2, weight=1)
        ttk.Label(card, text="Retry skipped albums", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(card, text=f'Blank uses "{SKIP_LOG}" in the output folder',
                  style="Muted.TLabel").grid(row=0, column=2, columnspan=5, sticky="e")
        ttk.Label(card, text="Skipped log").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(card, textvariable=self.skip_file).grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=10, pady=(8, 0))
        ttk.Button(card, text="Browse…", command=self._pick_skip_file).grid(
            row=1, column=3, pady=(8, 0))
        ttk.Label(card, text="Retry at").grid(row=1, column=4, sticky="w", padx=(14, 0), pady=(8, 0))
        self.retry_box = ttk.Combobox(card, textvariable=self.retry_threshold, state="readonly",
                                      width=6, values=[f"{t}%" for t in THRESHOLD_CHOICES])
        self.retry_box.grid(row=1, column=5, sticky="w", padx=(8, 0), pady=(8, 0))
        self.retry_button = ttk.Button(card, text="↻  Retry", command=self.start_retry)
        self.retry_button.grid(row=1, column=6, sticky="e", padx=(10, 0), pady=(8, 0))
        return card

    def _pick_skip_file(self):
        start = self.output.get().strip() or None
        chosen = filedialog.askopenfilename(
            title="Choose a skipped files log", initialdir=start,
            filetypes=[("Skipped files log", "*.log"), ("All files", "*")])
        if chosen:
            self.skip_file.set(chosen)

    def _build_advanced(self, parent):
        """Retry skipped albums and the sockseek settings, folded away by default."""
        wrap = ttk.Frame(parent, style="App.TFrame")
        wrap.columnconfigure(0, weight=1)
        self.advanced_toggle = ttk.Button(wrap, text="▸  Advanced", style="Link.TButton",
                                          command=self._toggle_advanced)
        self.advanced_toggle.grid(row=0, column=0, sticky="w")
        body = ttk.Frame(wrap, style="App.TFrame")
        body.columnconfigure(0, weight=1)
        self._build_retry(body).grid(row=0, column=0, sticky="ew")
        card = self._card(body)
        card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="sockseek program").grid(row=0, column=0, sticky="w")
        ttk.Entry(card, textvariable=self.sockseek).grid(row=0, column=1, sticky="ew", padx=10)
        ttk.Button(card, text="Browse…", command=self._pick_sockseek).grid(row=0, column=2)
        hint = ("Leave blank to use the built-in copy." if bundled_executable()
                else "Leave blank to find it on your PATH.")
        ttk.Label(card, text=hint, style="Muted.TLabel").grid(row=1, column=1, sticky="w", padx=10)
        ttk.Label(card, text="Extra options").grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(card, textvariable=self.sockseek_args).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=(8, 0))
        self.advanced_card = body
        self._show_advanced(self.show_advanced.get())
        return wrap

    def _toggle_advanced(self):
        self._show_advanced(not self.show_advanced.get())
        self._save()

    def _show_advanced(self, show: bool):
        self.show_advanced.set(show)
        if show:
            self.advanced_card.grid(row=1, column=0, sticky="ew", pady=(4, 0))
            self.advanced_toggle.configure(text="▾  Advanced")
        else:
            self.advanced_card.grid_remove()
            self.advanced_toggle.configure(text="▸  Advanced")

    def _build_controls(self, parent):
        bar = ttk.Frame(parent, style="App.TFrame")
        self.start_button = ttk.Button(bar, text="▶  Start", style="Accent.TButton",
                                       command=lambda: self.start(True))
        self.continue_button = ttk.Button(bar, text="Continue", style="Accent.TButton",
                                          command=self.on_continue, state="disabled")
        self.stop_button = ttk.Button(bar, text="■  Stop", style="Big.TButton",
                                      command=self.on_stop, state="disabled")
        self.scan_button = ttk.Button(bar, text="Scan only", style="Big.TButton",
                                      command=lambda: self.start(False))
        self.start_button.pack(side="left")
        self.continue_button.pack(side="left", padx=(10, 0))
        self.stop_button.pack(side="left", padx=(10, 0))
        self.scan_button.pack(side="right")
        return bar

    def _build_progress(self, parent):
        card = self._card(parent, "Progress")
        card.columnconfigure(0, weight=1)
        card.columnconfigure(1, weight=0)
        card.rowconfigure(5, weight=1)
        ttk.Label(card, textvariable=self.status, style="Status.TLabel").grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(card, textvariable=self.current, style="Current.TLabel").grid(
            row=2, column=0, sticky="w")
        self.bar = ttk.Progressbar(card, mode="determinate", style="Horizontal.TProgressbar")
        self.bar.grid(row=3, column=0, sticky="ew", pady=(6, 10))

        tiles = ttk.Frame(card, style="Card.TFrame")
        tiles.grid(row=4, column=0, sticky="ew")
        for i, (key, name, colour) in enumerate(STAT_TILES):
            tiles.columnconfigure(i, weight=1, uniform="tile")
            tile = ttk.Frame(tiles, style="Stat.TFrame", padding=(12, 8))
            tile.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
            ttk.Label(tile, textvariable=self.stats[key], style="StatValue.TLabel",
                      foreground=colour).pack(anchor="w")
            ttk.Label(tile, text=name, style="StatName.TLabel").pack(anchor="w")

        logbox = ttk.Frame(card, style="Card.TFrame")
        logbox.grid(row=5, column=0, sticky="nsew", pady=(10, 0))
        logbox.columnconfigure(0, weight=1)
        logbox.rowconfigure(0, weight=1)
        self.log_view = tk.Text(
            logbox, height=4, wrap="word", state="disabled", bg=FIELD, fg="#c9d5f5",
            insertbackground=TEXT, relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=BORDER, padx=10, pady=8,
            font=self.fonts["mono"])
        self.log_view.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(logbox, orient="vertical", command=self.log_view.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_view.configure(yscrollcommand=scroll.set)
        for tag, colour in (("done", GOOD), ("skipped", WARN), ("bad", BAD), ("head", TEXT)):
            self.log_view.tag_configure(tag, foreground=colour)
        return card

    def _folder_row(self, frame, row, label, var, title):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(frame, textvariable=var).grid(row=row, column=1, sticky="ew", padx=10, pady=(8, 0))
        ttk.Button(frame, text="Browse…",
                   command=lambda: var.set(filedialog.askdirectory(title=title) or var.get())
                   ).grid(row=row, column=2, pady=(8, 0))

    def _pick_sockseek(self):
        chosen = filedialog.askopenfilename(title="Find the sockseek program")
        if chosen:
            self.sockseek.set(chosen)

    # ------------------------------------------------- worker <-> UI messages

    def post(self, kind, value=None):
        """Thread-safe UI update: the worker posts, the UI thread applies."""
        self.messages.put((kind, value))

    def _append_log(self, text):
        stripped = text.strip()
        tag = None
        if stripped.startswith("Done:"):
            tag = "done"
        elif stripped.startswith("Skipped:"):
            tag = "skipped"
        elif stripped.startswith("Not upgraded:"):
            tag = "bad"
        elif stripped.startswith("["):
            tag = "head"
        self.log_view.configure(state="normal")
        self.log_view.insert("end", text + "\n", tag)
        self.log_view.see("end")
        self.log_view.configure(state="disabled")

    def _drain(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "log":
                    self._append_log(value)
                elif kind == "status":
                    self.status.set(value)
                elif kind == "current":
                    self.current.set(value)
                elif kind == "progress":
                    done, total = value
                    self.bar.configure(maximum=max(total, 1), value=done)
                elif kind == "stats":
                    for key, number in value.items():
                        self.stats[key].set(str(number))
                elif kind == "paused":
                    self.continue_button.configure(state="normal")
                    self.status.set(f"Paused after a batch of {value}. Click Continue when ready.")
                    self.current.set("")
                elif kind == "finished":
                    self._set_running(False)
                    self.current.set("")
                elif kind == "update_found":
                    self._show_update(value)
                elif kind == "no_update":
                    messagebox.showinfo(APP_NAME, f"You have the latest version ({__version__}).")
                elif kind == "update_text":
                    self.update_text.set(value)
                elif kind == "update_done":
                    self.update_text.set(f"Version {self.update.version} downloaded")
                    self.update_button.configure(text="Downloaded")
                    updater.show_in_folder(value)
                    messagebox.showinfo(
                        APP_NAME,
                        f"Version {self.update.version} was saved to:\n{value}\n\n"
                        "Close this app, unzip the new copy and use it in place of the old "
                        "one. Your settings and progress are kept.")
                elif kind == "update_ready":
                    self._update_ready(value)
                elif kind == "update_error":
                    self.update_text.set(f"Version {self.update.version} is available")
                    self.update_button.configure(state="normal", text="Try again")
                    messagebox.showerror(APP_NAME, f"Couldn't download the update: {value}")
                elif kind == "error":
                    self._set_running(False)
                    self.status.set(value)
                    messagebox.showerror(APP_NAME, value)
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    def _post_stats(self):
        counts = self.run.counts() if self.run else {}
        self.post("stats", {
            "done": counts.get(prog.DONE, 0) + counts.get(prog.PARTIAL, 0),
            "skipped": counts.get(prog.SKIPPED, 0),
            "missing": counts.get(prog.NOT_FOUND, 0) + counts.get(prog.FAILED, 0),
            "left": counts.get(prog.PENDING, 0),
        })

    def _set_running(self, running):
        state = "disabled" if running else "normal"
        for w in (self.scan_button, self.start_button, self.retry_button, self.log_check,
                  *self.mode_buttons):
            w.configure(state=state)
        for box in (self.batch_box, self.threshold_box, self.retry_box, self.time_limit_box):
            box.configure(state="disabled" if running else "readonly")
        self.stop_button.configure(state="normal" if running else "disabled")
        if not running:
            self.continue_button.configure(state="disabled")

    # ------------------------------------------------------------------- run

    def read_settings(self) -> Settings:
        library = resolve_folder(self.library.get())
        output = resolve_output_folder(self.output.get(), library)
        size = self.batch_size.get().strip()
        if not size.isdigit() or int(size) not in BATCH_CHOICES:
            raise ValueError("Pick how many albums per batch from the list.")
        return Settings(
            library=library,
            output=output,
            batch_size=int(size),
            threshold=int(self.threshold.get().rstrip("%")),
            write_skip_log=self.write_log.get(),
            recursive=self.mode.get() == "root",
        )

    def read_retry_settings(self):
        """Settings for retrying a skipped log: the mp3 folder isn't needed."""
        output = resolve_output_folder(self.output.get(), None)
        size = self.batch_size.get().strip()
        if not size.isdigit() or int(size) not in BATCH_CHOICES:
            raise ValueError("Pick how many albums per batch from the list.")
        raw = self.skip_file.get().strip().strip("'\"")
        skip_log = Path(raw).expanduser() if raw else output / SKIP_LOG
        if not skip_log.is_file():
            raise ValueError(f"Skipped files log not found: {skip_log}")
        settings = Settings(
            library=output, output=output, batch_size=int(size),
            threshold=int(self.retry_threshold.get().rstrip("%")),
            write_skip_log=self.write_log.get())
        return settings, skip_log

    def start_retry(self):
        self.start(True, retry=True)

    def start(self, download: bool, retry: bool = False):
        try:
            skip_log = None
            if retry:
                settings, skip_log = self.read_retry_settings()
            else:
                settings = self.read_settings()
            downloader = None
            if download:
                if not (self.username.get().strip() and self.password.get()):
                    if not messagebox.askyesno(
                        APP_NAME,
                        "No Soulseek username and password entered. Continue anyway? "
                        "(Only works if sockseek already has a login in its config file.)"):
                        return
                downloader = self.downloader_factory(
                    self.sockseek.get().strip() or None, self.sockseek_args.get(),
                    lambda line: self.post("log", line),
                    self.username.get().strip(), self.password.get(),
                    time_limit_minutes=parse_time_limit(self.time_limit.get()))
        except ValueError as err:
            messagebox.showerror(APP_NAME, str(err))
            return
        self._save()
        self.downloader = downloader
        self.stop_requested = False
        self.continue_event.clear()
        self.bar.configure(value=0)
        self._set_running(True)
        self.worker = threading.Thread(target=self._work, args=(settings, downloader, skip_log),
                                       daemon=True)
        self.worker.start()

    def _work(self, settings, downloader, skip_log=None):
        try:
            self.run = run = Run(settings, log=lambda text: self.post("log", text))
            if skip_log:
                self.post("status", "Reading the skipped albums…")
                remaining = run.scan_skipped(skip_log)
            else:
                self.post("status", "Scanning your mp3 folder…")
                remaining = run.scan()
            self._post_stats()
            if downloader is None or not remaining:
                self.post("status", f"Scan finished. {len(remaining)} albums still to do.")
            else:
                self.post("progress", (0, len(remaining)))
                self.post("status", f"Upgrading {len(remaining)} albums…")

                def album_done(done, total):
                    self.post("progress", (done, total))
                    self._post_stats()

                run.download_all(
                    remaining, downloader,
                    wait_to_continue=self._wait_for_continue,
                    should_stop=lambda: self.stop_requested,
                    on_album=album_done,
                    on_album_start=lambda row: self.post(
                        "current", f"Now: {row['album_artist']} – {row['album']}"),
                )
                self.post("status", "Stopped. Progress is saved." if self.stop_requested
                          else "Finished.")
            if skip_log:
                run.prune_skip_log(skip_log)
            self.post("finished")
        except Exception as err:  # show any failure in the window rather than dying silently
            self.post("error", str(err))

    def _wait_for_continue(self, batch_size) -> bool:
        self.post("paused", batch_size)
        self.continue_event.wait()
        self.continue_event.clear()
        return not self.stop_requested

    def on_continue(self):
        self.continue_button.configure(state="disabled")
        self.status.set("Continuing…")
        self.continue_event.set()

    def on_stop(self):
        self.stop_requested = True
        self.status.set("Stopping…")
        self.continue_event.set()  # release a paused run so it can stop
        cancel = getattr(self.downloader, "cancel", None)
        if cancel:
            cancel()  # stop the sockseek download running now, rather than waiting for it

    # ---------------------------------------------------------------- updates
    def check_for_update(self, manual=False):
        if self.update_checker is None:
            return
        def work():
            found = self.update_checker(__version__)
            self.post("update_found" if found else ("no_update" if manual else "ignore"), found)
        threading.Thread(target=work, daemon=True).start()

    def _show_update(self, update):
        self.update = update
        self.update_text.set(f"A new version, {update.version}, is available.")
        in_place = updater.can_install_in_place(self.install_root)
        self.update_button.configure(state="normal",
                                     text="Update now" if in_place else "Download")
        self.update_banner.pack(side="top", fill="x", pady=(12, 0))

    def download_update(self):
        update = self.update
        if self.prepared:
            return self.restart_to_update()
        if not update or not update.asset_url:
            return self._open_release_page()
        in_place = updater.can_install_in_place(self.install_root)
        self.update_button.configure(state="disabled", text="Downloading…")
        def progress(done, total):
            if total:
                self.post("update_text", f"Downloading {update.version}: {done * 100 // total}%")
        def work():
            try:
                if in_place:
                    self.post("update_ready", updater.prepare(update, self.install_root,
                                                              on_progress=progress))
                else:
                    self.post("update_done", updater.download(update, on_progress=progress))
            except Exception as err:
                self.post("update_error", str(err))
        threading.Thread(target=work, daemon=True).start()

    def _update_ready(self, prepared):
        self.prepared = prepared
        # Installs on Restart now, or when the app is next closed.
        self.update_text.set(f"Version {prepared.version} downloaded. Restart to install it.")
        self.update_button.configure(state="normal", text="Restart now")

    def restart_to_update(self):
        if self.worker is not None and self.worker.is_alive():
            if not messagebox.askyesno(
                    APP_NAME, "An upgrade run is in progress. Stop it and restart now? "
                    "Your progress is saved; the current album is tried again next run."):
                return
            self.on_stop()
        self.close(relaunch=True)

    def close(self, relaunch: bool = False):
        """Close the window, swapping in a downloaded update first if there is one."""
        self._save()
        if self.prepared:
            cancel = getattr(self.downloader, "cancel", None)
            if cancel:
                cancel()  # never leave sockseek running in the folder being replaced
            try:
                updater.launch_helper(self.prepared, relaunch=relaunch)
            except OSError as err:
                messagebox.showerror(APP_NAME, f"Couldn't install the update: {err}")
        self.root.destroy()

    def _open_release_page(self):
        import webbrowser
        webbrowser.open(self.update.page_url if self.update else updater.RELEASES_PAGE)

    # ---------------------------------------------------- icon, settings, about

    def _set_window_icon(self):
        icon = _base_dir() / "assets" / "icon.png"
        if icon.exists():
            try:
                full = tk.PhotoImage(file=str(icon))
                self._icon = full.subsample(8)   # 128 px for the window/taskbar
                self._logo = full.subsample(16)  # 64 px for the header
                self.root.iconphoto(True, self._icon)
            except tk.TclError:
                pass  # an icon is nice to have, never worth failing over

    def _load_saved(self):
        saved = settings_store.load(self.settings_file)
        for name in SAVED_FIELDS:
            if name in saved:
                if name == "batch_size" and str(saved[name]) not in map(str, BATCH_CHOICES):
                    continue  # older versions allowed any number
                if name == "time_limit" and saved[name] not in (
                        describe_time_limit(m) for m in TIME_LIMIT_CHOICES):
                    continue
                try:
                    getattr(self, name).set(saved[name])
                except tk.TclError:
                    pass

    def _save(self):
        settings_store.save({name: getattr(self, name).get() for name in SAVED_FIELDS},
                            self.settings_file)

    def show_about(self):
        version_file = bundled_dir() / "VERSION"
        sockseek = (version_file.read_text().strip() if version_file.exists()
                    else "sockseek is not bundled in this copy.")
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} {__version__}\n\n"
            "Includes sockseek by fiso64, used unmodified to search and download "
            "from Soulseek. sockseek is licensed under the GNU AGPL v3; its license "
            "is in the vendor/sockseek folder of this app, and its source code is at "
            "the link below.\n\n" + sockseek,
        )


def launch() -> int:
    root = tk.Tk()
    height = min(1000, root.winfo_screenheight() - 80)
    root.geometry(f"860x{height}")
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.close)
    root.mainloop()
    return 0
