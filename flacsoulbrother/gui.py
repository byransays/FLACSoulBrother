"""The app window: pick folders, set the batch size and match threshold, then
start. After each batch the run pauses until you click Continue."""

import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from flacsoulbrother import __version__, settings_store
from flacsoulbrother.library import resolve_folder, resolve_output_folder
from flacsoulbrother.soulseek import bundled_dir, bundled_executable
from flacsoulbrother.workflow import (
    BATCH_CHOICES, DEFAULT_BATCH, DEFAULT_THRESHOLD, SKIP_LOG, THRESHOLD_CHOICES, Run, Settings, make_downloader,
)


SAVED_FIELDS = ("library", "output", "mode", "batch_size", "threshold", "write_log",
                "sockseek", "sockseek_args", "username", "password", "remember_password")


class App:
    def __init__(self, root: tk.Tk, downloader_factory=make_downloader, settings_file=None):
        self.root = root
        self.settings_file = settings_file
        self.downloader_factory = downloader_factory
        self.messages = queue.Queue()
        self.continue_event = threading.Event()
        self.stop_requested = False
        self.worker = None

        root.title("FLAC Soul Brother")
        self._set_window_icon()
        root.minsize(640, 480)
        frame = ttk.Frame(root, padding=12)
        frame.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)

        self.library = tk.StringVar()
        self.mode = tk.StringVar(value="root")
        self.output = tk.StringVar()
        self.batch_size = tk.StringVar(value=str(DEFAULT_BATCH))
        self.threshold = tk.StringVar(value=f"{DEFAULT_THRESHOLD}%")
        self.write_log = tk.BooleanVar(value=True)
        self.sockseek = tk.StringVar()
        self.sockseek_args = tk.StringVar()
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.remember_password = tk.BooleanVar(value=False)
        self._load_saved()

        menubar = tk.Menu(root)
        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="About and licenses", command=self.show_about)
        menubar.add_cascade(label="Help", menu=help_menu)
        root.config(menu=menubar)

        row = 0
        row = self._folder_row(frame, row, "mp3 folder", self.library,
                               "Choose an album folder or a root folder of albums")
        modes = ttk.Frame(frame)
        modes.grid(row=row, column=1, sticky="w")
        self.mode_buttons = [
            ttk.Radiobutton(modes, text="Root folder (scan subfolders for albums)",
                            variable=self.mode, value="root"),
            ttk.Radiobutton(modes, text="Single album folder", variable=self.mode, value="single"),
        ]
        for b in self.mode_buttons:
            b.pack(side="left", padx=(0, 12))
        row += 1
        row = self._folder_row(frame, row, "Output folder", self.output,
                               "Choose where to save the FLAC downloads")

        ttk.Label(frame, text="Albums per batch").grid(row=row, column=0, sticky="w", pady=3)
        self.batch_box = ttk.Combobox(
            frame, textvariable=self.batch_size, state="readonly", width=6,
            values=[str(n) for n in BATCH_CHOICES],
        )
        self.batch_box.grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Label(frame, text="Match threshold").grid(row=row, column=0, sticky="w", pady=3)
        self.threshold_box = ttk.Combobox(
            frame, textvariable=self.threshold, state="readonly", width=6,
            values=[f"{t}%" for t in THRESHOLD_CHOICES],
        )
        self.threshold_box.grid(row=row, column=1, sticky="w")
        row += 1

        self.log_check = ttk.Checkbutton(
            frame, text=f'Write skipped albums to "{SKIP_LOG}"', variable=self.write_log)
        self.log_check.grid(row=row, column=1, sticky="w", pady=3)
        row += 1

        login = ttk.LabelFrame(frame, text="Soulseek login", padding=8)
        login.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
        login.columnconfigure(1, weight=1)
        ttk.Label(login, text="Username").grid(row=0, column=0, sticky="w")
        ttk.Entry(login, textvariable=self.username).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Label(login, text="Password").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(login, textvariable=self.password, show="*").grid(
            row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
        ttk.Checkbutton(login, text="Remember password", variable=self.remember_password).grid(
            row=2, column=1, sticky="w", padx=6)
        ttk.Label(login, text="No account? Any new username and password signs you up.",
                  foreground="gray").grid(row=3, column=1, sticky="w", padx=6)
        row += 1

        advanced = ttk.LabelFrame(frame, text="Advanced", padding=8)
        advanced.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(0, 6))
        advanced.columnconfigure(1, weight=1)
        ttk.Label(advanced, text="sockseek program").grid(row=0, column=0, sticky="w")
        ttk.Entry(advanced, textvariable=self.sockseek).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(advanced, text="Browse...", command=self._pick_sockseek).grid(row=0, column=2)
        hint = ("Leave blank to use the built-in copy." if bundled_executable()
                else "Leave blank to find it on your PATH.")
        ttk.Label(advanced, text=hint, foreground="gray").grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(advanced, text="Extra options").grid(row=2, column=0, sticky="w")
        ttk.Entry(advanced, textvariable=self.sockseek_args).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=6)
        row += 1

        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
        self.scan_button = ttk.Button(buttons, text="Scan only", command=lambda: self.start(False))
        self.start_button = ttk.Button(buttons, text="Start", command=lambda: self.start(True))
        self.continue_button = ttk.Button(buttons, text="Continue", command=self.on_continue,
                                          state="disabled")
        self.stop_button = ttk.Button(buttons, text="Stop", command=self.on_stop, state="disabled")
        for b in (self.scan_button, self.start_button, self.continue_button, self.stop_button):
            b.pack(side="left", padx=(0, 6))
        row += 1

        self.bar = ttk.Progressbar(frame, mode="determinate")
        self.bar.grid(row=row, column=0, columnspan=3, sticky="ew")
        row += 1
        self.status = tk.StringVar(value="Choose your folders, then click Start.")
        ttk.Label(frame, textvariable=self.status).grid(row=row, column=0, columnspan=3, sticky="w")
        row += 1

        self.log_view = ScrolledText(frame, height=14, state="disabled", wrap="word")
        self.log_view.grid(row=row, column=0, columnspan=3, sticky="nsew", pady=(6, 0))
        frame.rowconfigure(row, weight=1)

        self.root.after(100, self._drain)

    def _folder_row(self, frame, row, label, var, title):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
        ttk.Entry(frame, textvariable=var).grid(row=row, column=1, sticky="ew", padx=6)
        ttk.Button(frame, text="Browse...",
                   command=lambda: var.set(filedialog.askdirectory(title=title) or var.get())
                   ).grid(row=row, column=2)
        return row + 1

    def _pick_sockseek(self):
        chosen = filedialog.askopenfilename(title="Find the sockseek program")
        if chosen:
            self.sockseek.set(chosen)

    # Thread-safe UI updates: the worker puts messages, the UI thread applies them.
    def post(self, kind, value=None):
        self.messages.put((kind, value))

    def _drain(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "log":
                    self.log_view.configure(state="normal")
                    self.log_view.insert("end", value + "\n")
                    self.log_view.see("end")
                    self.log_view.configure(state="disabled")
                elif kind == "status":
                    self.status.set(value)
                elif kind == "progress":
                    done, total = value
                    self.bar.configure(maximum=total, value=done)
                elif kind == "paused":
                    self.continue_button.configure(state="normal")
                    self.status.set(f"Paused after a batch of {value}. Click Continue when ready.")
                elif kind == "finished":
                    self._set_running(False)
                elif kind == "error":
                    self._set_running(False)
                    self.status.set(value)
                    messagebox.showerror("FLAC Soul Brother", value)
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    def _set_running(self, running):
        state = "disabled" if running else "normal"
        for w in (self.scan_button, self.start_button, self.log_check, *self.mode_buttons):
            w.configure(state=state)
        for box in (self.batch_box, self.threshold_box):
            box.configure(state="disabled" if running else "readonly")
        self.stop_button.configure(state="normal" if running else "disabled")
        if not running:
            self.continue_button.configure(state="disabled")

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

    def start(self, download: bool):
        try:
            settings = self.read_settings()
            downloader = None
            if download:
                if not (self.username.get().strip() and self.password.get()):
                    if not messagebox.askyesno(
                        "FLAC Soul Brother",
                        "No Soulseek username and password entered. Continue anyway? "
                        "(Only works if sockseek already has a login in its config file.)"):
                        return
                downloader = self.downloader_factory(
                    self.sockseek.get().strip() or None, self.sockseek_args.get(),
                    lambda line: self.post("log", line),
                    self.username.get().strip(), self.password.get())
        except ValueError as err:
            messagebox.showerror("FLAC Soul Brother", str(err))
            return
        self._save()
        self.stop_requested = False
        self.continue_event.clear()
        self.bar.configure(value=0)
        self._set_running(True)
        self.worker = threading.Thread(target=self._work, args=(settings, downloader), daemon=True)
        self.worker.start()

    def _work(self, settings, downloader):
        try:
            run = Run(settings, log=lambda text: self.post("log", text))
            remaining = run.scan()
            if downloader is None or not remaining:
                self.post("status", f"Scan finished. {len(remaining)} albums still to do.")
            else:
                self.post("progress", (0, len(remaining)))
                self.post("status", f"Upgrading {len(remaining)} albums...")
                run.download_all(
                    remaining, downloader,
                    wait_to_continue=self._wait_for_continue,
                    should_stop=lambda: self.stop_requested,
                    on_album=lambda done, total: self.post("progress", (done, total)),
                )
                self.post("status", "Stopped. Progress is saved." if self.stop_requested
                          else "Finished.")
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
        self.status.set("Continuing...")
        self.continue_event.set()

    def on_stop(self):
        self.stop_requested = True
        self.status.set("Stopping after the current album...")
        self.continue_event.set()  # release a paused run so it can stop

    def _set_window_icon(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        icon = base / "assets" / "icon.png"
        if icon.exists():
            try:
                self._icon = tk.PhotoImage(file=str(icon)).subsample(8)  # 1024 -> 128 px
                self.root.iconphoto(True, self._icon)
            except tk.TclError:
                pass  # an icon is nice to have, never worth failing over

    def _load_saved(self):
        saved = settings_store.load(self.settings_file)
        for name in SAVED_FIELDS:
            if name in saved:
                if name == "batch_size" and str(saved[name]) not in map(str, BATCH_CHOICES):
                    continue  # older versions allowed any number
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
            "About FLAC Soul Brother",
            f"FLAC Soul Brother {__version__}\n\n"
            "Includes sockseek by fiso64, used unmodified to search and download "
            "from Soulseek. sockseek is licensed under the GNU AGPL v3; its license "
            "is in the vendor/sockseek folder of this app, and its source code is at "
            "the link below.\n\n" + sockseek,
        )


def launch() -> int:
    root = tk.Tk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app._save(), root.destroy()))
    root.mainloop()
    return 0
