"""Photo Sorter window."""
import ctypes
import json
import os
import queue
import subprocess
import threading
import time
import traceback
import tkinter as tk
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

import core
from gallery import Gallery
import ocr
import visual
from strings import LANGUAGES, STRINGS
from viewer import Viewer

HERE = core.data_dir()
RULES_FILE = HERE / "rules.txt"
SETTINGS_FILE = HERE / "settings.json"
DB_FILE = HERE / "cache.db"
LOG_FILE = HERE / "errors.log"
SIZES = {"small": 96, "medium": 128, "large": 192}

# Light table: neutral ground, teal actions, highlighter yellow for matches.
THEMES = {
    "light": {"paper": "#FFFFFF", "surface": "#EEF1F4", "table": "#DDE3E9", "ink": "#18212B",
              "muted": "#5C6975", "accent": "#0B6E75", "accent_hover": "#08555B", "marker": "#FFE45C"},
    "dark": {"paper": "#2A313B", "surface": "#1F252D", "table": "#39434F", "ink": "#E8EDF2",
             "muted": "#9FACB9", "accent": "#17848B", "accent_hover": "#1C9BA3", "marker": "#8A7300"},
}
FONT = "Segoe UI"
THRESHOLD = 0.12  # lowest similarity for a visual match; the slider changes it
FILTERS = {
    "all": lambda group: True,
    "with_copies": lambda group: len(group) > 1,
    "without_text": lambda group: not group[0].error and not group[0].text.strip(),
    "broken": lambda group: bool(group[0].error),
}


def load_settings() -> dict:
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def thumbnail(path: Path, size: int) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    try:
        img = core.open_rgb(path)
        img.thumbnail((size, size))
        canvas.paste(img, ((size - img.width) // 2, (size - img.height) // 2))
    except Exception:  # a broken file shows as an empty square
        pass
    return canvas


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        settings = load_settings()
        self.scale = root.winfo_fpixels("1i") / 96
        self.language = settings.get("language") if settings.get("language") in STRINGS else "en"
        self.theme = settings.get("theme") if settings.get("theme") in THEMES else "light"
        saved_folder = Path(str(settings.get("folder") or ""))
        self.folder: Path | None = saved_folder if settings.get("folder") and saved_folder.is_dir() else None
        self.groups: list[list[core.Item]] = []
        self.shown: list[list[core.Item]] = []
        self.thumbs: dict[Path, ImageTk.PhotoImage] = {}
        self.shown_key = None
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.busy = False
        self.state = ("ready" if self.folder else "start", {})
        self.query = tk.StringVar()
        self.mode = tk.StringVar(value="text")
        self.view = tk.StringVar(value="all")
        self.order = tk.StringVar(value="name")
        self.by_month = tk.BooleanVar(value=bool(settings.get("by_month")))
        self.size = tk.StringVar(value=settings.get("size") if settings.get("size") in SIZES else "medium")
        self.originals: dict[Path, Image.Image] = {}  # thumbnails at the largest size
        self.language_var = tk.StringVar(value=self.language)
        self.threshold = tk.DoubleVar(value=THRESHOLD)
        self.pending = None
        self.similar_to = None
        self.viewer: Viewer | None = None
        self.words: dict[Path, list] = {}  # word positions of previewed photos
        self.picture = None
        self.photo = None
        self.page = None
        saved_rules = core.read_rules(RULES_FILE)
        self.rules_text = self.t("default_rules") if saved_rules is None else saved_rules

        root.minsize(self.px(900), self.px(740))
        saved = str(settings.get("geometry") or "")
        usable = core.on_screen(saved, root.winfo_screenwidth(), root.winfo_screenheight())
        root.geometry(saved if usable else f"{self.px(1180)}x{self.px(820)}")
        if settings.get("maximized"):
            root.state("zoomed")
        root.report_callback_exception = self.unexpected
        self.build()
        self.query.trace_add("write", lambda *_: self.schedule())
        self.bind_keys()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_id = root.after(100, self.poll)
        if self.folder:
            root.after(300, self.scan)  # the last folder loads by itself; already-read photos are cached, so it is fast

    # ---- setup ----

    def px(self, value: int) -> int:
        return int(value * self.scale)

    def t(self, key: str, **values):
        text = STRINGS[self.language][key]
        return text.format(**values) if values else text

    @property
    def colors(self) -> dict:
        return THEMES[self.theme]

    def style(self):
        c = self.colors
        self.root.configure(bg=c["surface"])
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=c["surface"], foreground=c["ink"], font=(FONT, 10))
        flat = dict(borderwidth=0, padding=(self.px(14), self.px(7)))
        for name, bg, fg, hover in (
            ("TButton", c["paper"], c["ink"], c["table"]),
            ("Accent.TButton", c["accent"], "#FFFFFF", c["accent_hover"]),
        ):
            style.configure(name, background=bg, foreground=fg, focuscolor=fg, lightcolor=bg, darkcolor=bg,
                            bordercolor=bg, **flat)
            style.map(name, background=[("disabled", c["table"]), ("active", hover)],
                      foreground=[("disabled", c["muted"])],
                      lightcolor=[("disabled", c["table"]), ("active", hover)],
                      darkcolor=[("disabled", c["table"]), ("active", hover)],
                      bordercolor=[("disabled", c["table"]), ("active", hover)])
        # Choice buttons: the selected one is inverted.
        style.configure("Mode.Toolbutton", background=c["table"], foreground=c["ink"], focuscolor=c["muted"],
                        borderwidth=0, padding=(self.px(12), self.px(5)))
        style.map("Mode.Toolbutton", background=[("selected", c["ink"]), ("active", c["paper"])],
                  foreground=[("selected", c["surface"])])
        style.configure("TCheckbutton", background=c["surface"], foreground=c["muted"], focuscolor=c["muted"],
                        indicatorbackground=c["paper"], indicatorforeground=c["ink"])
        style.map("TCheckbutton", background=[("active", c["surface"])])
        style.configure("Title.TLabel", font=(FONT, 19, "bold"))
        style.configure("Muted.TLabel", foreground=c["muted"])
        style.configure("TProgressbar", background=c["accent"], troughcolor=c["table"], borderwidth=0,
                        bordercolor=c["table"], lightcolor=c["accent"], darkcolor=c["accent"], thickness=self.px(4))
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        style.configure("Vertical.TScrollbar", background=c["table"], troughcolor=c["paper"], borderwidth=0,
                        bordercolor=c["paper"], lightcolor=c["table"], darkcolor=c["table"], gripcount=0)
        style.map("Vertical.TScrollbar", **{
            option: [("disabled", c["paper"]), ("active", c["table"])]
            for option in ("background", "lightcolor", "darkcolor")
        })
        style.configure("Horizontal.TScale", background=c["accent"], troughcolor=c["table"], borderwidth=0,
                        lightcolor=c["accent"], darkcolor=c["accent"], bordercolor=c["surface"])

    def button(self, parent, key: str, command, style: str = "TButton"):
        return ttk.Button(parent, text=self.t(key), command=command, style=style, cursor="hand2")

    def choice(self, parent, text: str, variable, value: str, command):
        return ttk.Radiobutton(parent, text=text, variable=variable, value=value, command=command,
                               style="Mode.Toolbutton", cursor="hand2")

    def muted(self, parent, key: str):
        return ttk.Label(parent, text=self.t(key), style="Muted.TLabel")

    def text_box(self, parent, **options):
        c = self.colors
        return tk.Text(parent, bg=c["paper"], fg=c["ink"], relief="flat", font=(FONT, 10), wrap="word",
                       padx=self.px(10), pady=self.px(8), insertbackground=c["ink"],
                       highlightthickness=self.px(1), highlightbackground=c["table"],
                       highlightcolor=c["accent"], **options)

    def build(self):
        """Builds the window from scratch. Also called when the language or theme changes."""
        if self.page is not None:
            self.rules_text = self.rules.get("1.0", "end-1c")
            self.page.destroy()
        self.style()
        c = self.colors
        gap, edge = self.px(10), self.px(20)
        self.root.title(self.t("title"))
        page = self.page = ttk.Frame(self.root, padding=edge)
        page.pack(fill="both", expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(5, weight=1)

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text=self.t("title"), style="Title.TLabel").pack(side="left")
        self.button(header, "light" if self.theme == "dark" else "dark", self.toggle_theme).pack(side="right")
        languages = ttk.Frame(header)
        languages.pack(side="right", padx=gap)
        for code, name in LANGUAGES.items():
            self.choice(languages, name, self.language_var, code, self.change_language).pack(side="left")

        actions = ttk.Frame(page)
        actions.grid(row=1, column=0, sticky="ew", pady=(gap, gap))
        self.pick_button = self.button(actions, "choose", self.pick)
        self.pick_button.pack(side="left")
        self.scan_button = self.button(actions, "stop" if self.busy else "scan", self.scan_or_stop, "Accent.TButton")
        self.scan_button.pack(side="left", padx=gap)
        self.status = ttk.Label(actions, style="Muted.TLabel")
        self.status.pack(side="left")
        self.path_label = ttk.Label(actions, text=self.folder.name if self.folder else "", style="Muted.TLabel")
        self.path_label.pack(side="right")

        search = ttk.Frame(page)
        search.grid(row=2, column=0, sticky="ew")
        search.columnconfigure(0, weight=1)
        modes = ttk.Frame(search)
        modes.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, gap))
        for value in ("text", "visual"):
            self.choice(modes, self.t("mode_" + value), self.mode, value, self.change_mode).pack(side="left")
        if self.mode.get() == "visual":
            ttk.Scale(modes, from_=0.06, to=0.18, variable=self.threshold, length=self.px(160),
                      command=lambda _value: self.schedule()).pack(side="right")
            self.muted(modes, "strictness").pack(side="right", padx=gap)
        self.muted(search, "search_visual" if self.mode.get() == "visual" else "search").grid(
            row=1, column=0, sticky="w")
        self.entry = tk.Entry(search, textvariable=self.query, font=(FONT, 16), bg=c["paper"], fg=c["ink"],
                              relief="flat", insertbackground=c["ink"], highlightthickness=self.px(2),
                              highlightbackground=c["table"], highlightcolor=c["accent"])
        self.entry.grid(row=2, column=0, sticky="ew", ipady=self.px(7))
        self.clear_button = self.button(search, "clear", self.clear)
        self.rule_button = self.button(search, "add_rule", self.add_rule)
        self.copy_button = self.button(search, "copy", self.copy_results)
        for column, button in enumerate((self.clear_button, self.rule_button, self.copy_button), 1):
            button.grid(row=2, column=column, sticky="ns", padx=(gap, 0))

        self.progress = ttk.Progressbar(page)
        self.progress.grid(row=3, column=0, sticky="ew", pady=self.px(6))
        page.rowconfigure(3, minsize=self.px(16))  # keeps the layout still while the bar is hidden
        if not self.busy:
            self.progress.grid_remove()

        chips = ttk.Frame(page)
        chips.grid(row=4, column=0, sticky="ew", pady=(0, gap))
        self.export_button = self.button(chips, "export", self.export)
        self.export_button.pack(side="right", padx=(gap, 0))
        for size in ("large", "medium", "small"):
            self.choice(chips, self.t("size_" + size), self.size, size, self.change_size).pack(side="right")
        ttk.Frame(chips, width=gap).pack(side="right")
        for order in ("largest", "newest", "name"):
            self.choice(chips, self.t("order_" + order), self.order, order, self.refresh).pack(side="right")
        self.chips = {}
        for name in FILTERS:
            self.chips[name] = self.choice(chips, self.t(name), self.view, name, self.refresh)
            self.chips[name].pack(side="left", padx=(0, self.px(4)))

        body = ttk.Frame(page)
        body.grid(row=5, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1, uniform="body")
        body.columnconfigure(1, weight=1, uniform="body")
        body.rowconfigure(0, weight=1)

        self.gallery = Gallery(body, c, self.scale, self.picked, self.view_selected, self.context_menu,
                               SIZES[self.size.get()])
        self.gallery.canvas.bind("<space>", self.view_selected)
        self.gallery.grid(row=0, column=0, sticky="nsew", padx=(0, gap))
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(right, bg=c["table"], highlightthickness=0, width=1, height=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _event: self.draw())
        self.canvas.bind("<Double-Button-1>", self.view_selected)
        self.info = ttk.Label(right, style="Muted.TLabel")
        self.info.grid(row=1, column=0, sticky="w", pady=(self.px(4), 0))
        tools = ttk.Frame(right)
        tools.grid(row=2, column=0, sticky="ew", pady=self.px(6))
        self.tools = [
            self.button(tools, "view", self.view_selected),
            self.button(tools, "open", self.open_selected),
            self.button(tools, "reveal", self.reveal),
            self.button(tools, "copy_text", self.copy_text),
            self.button(tools, "similar", self.find_similar),
        ]
        for number, button in enumerate(self.tools):  # two rows, so nothing is cut off when narrow
            row, column = divmod(number, 3)
            tools.columnconfigure(column, weight=1, uniform="tool")
            button.grid(row=row, column=column, sticky="ew", padx=(0, self.px(6)), pady=(0, self.px(4)))
        self.muted(right, "found_text").grid(row=3, column=0, sticky="w")
        self.found = self.text_box(right, height=4, width=1, state="disabled")
        self.found.tag_configure("hit", background=c["marker"])
        self.found.grid(row=4, column=0, sticky="ew")

        self.welcome = tk.Frame(body, bg=c["paper"])
        inner = tk.Frame(self.welcome, bg=c["paper"])
        inner.place(relx=0.5, rely=0.5, anchor="center")
        for key, font, colour in (("welcome", (FONT, 20, "bold"), c["ink"]), ("welcome_hint", (FONT, 11), c["muted"])):
            tk.Label(inner, text=self.t(key), font=font, fg=colour, bg=c["paper"]).pack(pady=(0, gap))
        self.button(inner, "choose", self.pick, "Accent.TButton").pack(pady=(gap, 0))

        bottom = ttk.Frame(page)
        bottom.grid(row=6, column=0, sticky="ew", pady=(gap, 0))
        bottom.columnconfigure(0, weight=1)
        self.muted(bottom, "rules").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(bottom, text=self.t("by_month"), variable=self.by_month, command=self.save_settings).grid(
            row=0, column=1, sticky="e")
        self.rules = self.text_box(bottom, height=4, width=1, undo=True)
        self.rules.grid(row=1, column=0, sticky="ew")
        self.rules.insert("1.0", self.rules_text)
        self.rules.edit_reset()
        self.sort_button = self.button(bottom, "sort", self.sort, "Accent.TButton")
        self.sort_button.grid(row=1, column=1, sticky="sew", padx=(gap, 0))
        self.unique_button = self.button(bottom, "copy_unique", self.copy_without_duplicates)
        self.unique_button.grid(row=1, column=1, sticky="new", padx=(gap, 0))

        self.set_status(self.state[0], **self.state[1])
        self.refresh()

    def bind_keys(self):
        self.root.bind("<Control-o>", lambda _e: None if self.busy else self.pick())
        self.root.bind("<F5>", lambda _e: None if self.busy or not self.folder else self.scan())
        self.root.bind("<Control-f>", lambda _e: self.entry.focus_set())
        self.root.bind("<Escape>", lambda _e: self.clear())

    # ---- settings and status ----

    def save_settings(self):
        try:
            SETTINGS_FILE.write_text(json.dumps({
                "language": self.language, "theme": self.theme, "folder": str(self.folder or ""),
                "by_month": self.by_month.get(),
                "size": self.size.get(), "geometry": self.root.geometry(),
                "maximized": self.root.state() == "zoomed",
            }), encoding="utf-8")
        except OSError:
            pass

    def change_language(self):
        # If the user has not edited the rules, the sample rules follow the new language.
        untouched = self.rules.get("1.0", "end").strip() == self.t("default_rules").strip()
        self.language = self.language_var.get()
        if untouched:
            self.rules.delete("1.0", "end")
            self.rules.insert("1.0", self.t("default_rules"))
        self.build()
        self.save_settings()

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.build()
        self.save_settings()

    def make_thumbs(self):
        side = self.px(SIZES[self.size.get()])
        self.thumbs = {}
        for path, image in self.originals.items():
            small = image.copy()
            small.thumbnail((side, side))
            self.thumbs[path] = ImageTk.PhotoImage(small)

    def change_size(self):
        self.make_thumbs()
        self.build()
        self.save_settings()

    def unexpected(self, kind, error, trace):
        """There is no console under pythonw, so say it on screen and keep the details."""
        try:
            with LOG_FILE.open("a", encoding="utf-8") as log:
                log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n{''.join(traceback.format_exception(kind, error, trace))}\n")
        except OSError:
            pass
        messagebox.showerror(self.t("title"), self.t("unexpected"))

    def set_status(self, key: str, **values):
        self.state = (key, values)
        self.status.configure(text=self.t(key, **values))

    def set_buttons(self):
        idle = not self.busy
        searched = bool(self.query.get().strip())
        for button, enabled in (
            (self.pick_button, idle),
            (self.scan_button, self.folder is not None and not self.stop_event.is_set()),
            (self.sort_button, idle and bool(self.groups)),
            (self.unique_button, idle and bool(self.groups)),
            (self.copy_button, idle and bool(self.chosen())),
            (self.rule_button, searched),
            (self.clear_button, searched or self.similar_to is not None),
            (self.export_button, idle and bool(self.shown)),
        ):
            button.state(["!disabled"] if enabled else ["disabled"])
        several = len(self.gallery.selected) > 1
        self.copy_button.configure(
            text=self.t("copy_selected", n=len(self.gallery.selected)) if several else self.t("copy"))

    def close(self):
        self.stop_event.set()
        try:
            RULES_FILE.write_text(self.rules.get("1.0", "end").strip() + "\n", encoding="utf-8")
        except OSError:
            pass
        self.save_settings()
        self.root.after_cancel(self.poll_id)
        self.root.destroy()

    # ---- scanning ----

    def pick(self):
        chosen = filedialog.askdirectory()
        if chosen:
            self.folder = Path(chosen)
            self.groups = []
            self.thumbs = {}
            self.originals = {}
            self.similar_to = None
            self.words = {}
            self.path_label.configure(text=self.folder.name)
            self.set_status("ready")
            self.view.set("all")
            self.refresh()
            self.save_settings()

    def scan_or_stop(self):
        if self.busy:
            self.stop_event.set()
            self.set_status("stopping")
            self.set_buttons()
        else:
            self.scan()

    def scan(self):
        self.busy = True
        self.stop_event.clear()
        self.started = time.monotonic()
        self.groups = []
        self.thumbs = {}
        self.originals = {}
        self.similar_to = None
        self.words = {}
        self.view.set("all")
        self.scan_button.configure(text=self.t("stop"))
        self.progress.configure(value=0)
        self.progress.grid()
        self.set_status("scanning")
        self.refresh()
        threading.Thread(target=self.work, args=(self.folder, self.px(SIZES["large"])), daemon=True).start()

    def work(self, folder: Path, size: int):
        try:
            embed = None
            if visual.available():
                try:
                    visual.text_vector("warmup")  # so the first visual search does not freeze the window
                    embed = visual.image_vector
                except Exception:
                    embed = None
            items = core.scan(
                folder, ocr.read_text, DB_FILE, lambda n, total: self.events.put(("progress", n, total)),
                embed, self.stop_event.is_set,
            )
            groups = core.group_duplicates(items)
            pictures = {g[0].path: thumbnail(g[0].path, size) for g in groups}
            self.events.put(("done", groups, pictures))
        except Exception as error:
            self.events.put(("failed", str(error)))

    def show_progress(self, done: int, total: int):
        left = core.eta_seconds(time.monotonic() - self.started, done, total)
        if left is None or left < 5:
            self.set_status("progress", n=done, total=total)
            return
        spoken = self.t("seconds", n=left) if left < 90 else self.t("minutes", n=round(left / 60))
        self.set_status("progress_left", n=done, total=total, left=spoken)

    def poll(self):
        while not self.events.empty():
            event = self.events.get()
            if event[0] == "words":
                self.words[event[1]] = event[2]
                self.draw()
                if self.viewer is not None and self.viewer.winfo_exists():
                    self.viewer.draw()
                continue
            if event[0] == "progress":
                self.progress.configure(maximum=event[2], value=event[1])
                if not self.stop_event.is_set():
                    self.show_progress(event[1], event[2])
                continue
            stopped = self.stop_event.is_set()
            self.stop_event.clear()
            self.busy = False
            self.progress.grid_remove()
            self.scan_button.configure(text=self.t("scan"))
            if event[0] == "failed":
                self.set_status("ready")
                self.set_buttons()
                messagebox.showerror(self.t("scan_failed"), event[1])
                continue
            self.groups = sorted(event[1], key=lambda g: str(g[0].path).lower())
            self.originals = event[2]
            self.make_thumbs()
            if stopped:
                self.set_status("stopped", photos=len(self.groups))
            elif self.groups:
                self.set_summary()
            else:
                self.set_status("empty")
            self.refresh()
        self.poll_id = self.root.after(100, self.poll)

    # ---- search and preview ----

    def schedule(self):
        """Waits briefly so visual search does not run the model on every keystroke."""
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = None
        if self.mode.get() == "visual":
            self.pending = self.root.after(400, self.refresh)
        else:
            self.refresh()

    def change_mode(self):
        if self.mode.get() == "visual" and not visual.available():
            self.mode.set("text")
            self.set_status("no_model")
        self.build()

    def looks(self, item: core.Item, description: str) -> bool:
        return visual.score(item.vector, description) >= self.threshold.get()

    def find_similar(self):
        group = self.selected_group()
        if not group:
            return
        self.query.set("")
        self.similar_to = group
        self.view.set("all")
        self.order.set("name")
        self.refresh()
        self.set_status("similar_to", name=group[0].path.name)

    def search_results(self) -> list:
        query = self.query.get().strip()
        if query:
            self.similar_to = None
        if self.similar_to:
            return [self.similar_to] + core.similar(self.groups, self.similar_to)
        if not query:
            return list(self.groups)
        if self.mode.get() == "visual":
            scored = [(visual.score(g[0].vector, query), g) for g in self.groups]
            scored.sort(key=lambda pair: -pair[0])
            return [g for value, g in scored if value >= self.threshold.get()]
        return [g for g in self.groups if core.matches(query, g[0].text) or core.matches(query, g[0].path.name)]

    def refresh(self):
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = None
        keep = self.selected()
        found = self.search_results()
        for name, chip in self.chips.items():
            count = sum(1 for group in found if FILTERS[name](group))
            chip.configure(text=f"{self.t(name)}  {count}")
        self.shown = [group for group in found if FILTERS[self.view.get()](group)]
        # Visual results stay ranked by likeness unless another order is chosen.
        ranked = self.order.get() == "name" and (
            self.similar_to or (self.mode.get() == "visual" and self.query.get().strip()))
        if not ranked:
            self.shown = core.sort_groups(self.shown, self.order.get())
        kept = next((i for i, g in enumerate(self.shown) if g[0] is keep), 0 if self.shown else None)
        tiles = []
        for group in self.shown:
            badge = "!" if group[0].error else (f"×{len(group)}" if len(group) > 1 else "")
            tiles.append((self.thumbs.get(group[0].path), group[0].path.name, badge))
        self.gallery.show(tiles, kept)
        self.set_buttons()
        if self.folder or self.groups:
            self.welcome.place_forget()
        else:
            self.welcome.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.welcome.lift()
        if kept is None:
            self.picture = None
            self.info.configure(text="")
            for button in self.tools:
                button.state(["disabled"])
            self.draw()
            self.show_text("")
        else:
            self.preview()

    def selected_group(self):
        index = self.gallery.index if self.page is not None and self.gallery.winfo_exists() else None
        return self.shown[index] if index is not None and index < len(self.shown) else None

    def selected(self):
        group = self.selected_group()
        return group[0] if group else None
    def picked(self):
        self.preview()
        self.set_buttons()

    def context_menu(self, x: int, y: int):
        c = self.colors
        menu = tk.Menu(self.root, tearoff=False, bg=c["paper"], fg=c["ink"], activebackground=c["accent"],
                       activeforeground="#FFFFFF", font=(FONT, 10), borderwidth=0)
        item = self.selected()
        if len(self.gallery.selected) > 1:
            menu.add_command(label=self.t("copy_selected", n=len(self.gallery.selected)), command=self.copy_results)
            menu.add_separator()
        for key, command, enabled in (
            ("view", self.view_selected, True),
            ("open", self.open_selected, True),
            ("reveal", self.reveal, True),
            ("copy_text", self.copy_text, bool(item and item.text.strip())),
            ("similar", self.find_similar, bool(item and item.vector)),
        ):
            menu.add_command(label=self.t(key), command=command, state="normal" if enabled else "disabled")
        self.menu = menu
        menu.tk_popup(x, y)

    def chosen(self) -> list:
        """Groups to copy: the hand-picked ones when more than one is selected, else the search results."""
        if len(self.gallery.selected) > 1:
            return [self.shown[i] for i in sorted(self.gallery.selected) if i < len(self.shown)]
        return self.shown if self.query.get().strip() else []

    def preview(self, _event=None):
        group = self.selected_group()
        if not group:
            return
        item = group[0]
        details = [item.path.name]
        try:
            self.picture = core.open_rgb(item.path)
            details.append(f"{self.picture.width} × {self.picture.height}")
            details.append(f"{item.path.stat().st_size / 1024:,.0f} KB")
        except Exception:
            self.picture = None
        info = "    ".join(details)
        if len(group) > 1:
            names = ", ".join(str(copy.path.relative_to(self.folder)) for copy in group[1:])
            info += "\n" + self.t("copies_of", names=names)
        self.info.configure(text=info, wraplength=max(self.canvas.winfo_width(), self.px(300)))
        for button, enabled in zip(self.tools, (True, True, True, bool(item.text.strip()), bool(item.vector))):
            button.state(["!disabled"] if enabled else ["disabled"])
        self.draw()
        self.show_text(self.t("unreadable") if item.error else item.text or self.t("no_text_found"))
        self.locate(item)

    def searched_words(self) -> str:
        return self.query.get().strip() if self.mode.get() == "text" else ""

    def locate(self, item: core.Item):
        """Reads word positions in the background so matches can be marked on the photo."""
        if not self.searched_words() or not item.text or item.path in self.words:
            return
        self.words[item.path] = []

        def read(path: Path):
            try:
                self.events.put(("words", path, ocr.read_words(path)))
            except Exception:  # marking is a nicety; the preview works without it
                pass

        threading.Thread(target=read, args=(item.path,), daemon=True).start()

    def draw(self):
        self.canvas.delete("all")
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 40 or height < 40:
            return
        if self.picture is not None:
            img = self.picture.copy()
            img.thumbnail((width - self.px(24), height - self.px(24)))
            self.photo = ImageTk.PhotoImage(img)
            self.canvas.create_image(width // 2, height // 2, image=self.photo)
            item = self.selected()
            if item and self.searched_words():
                left, top = width // 2 - img.width / 2, height // 2 - img.height / 2
                for x, y, w, h in core.matching_boxes(self.searched_words(), self.words.get(item.path, [])):
                    self.canvas.create_rectangle(
                        left + x * img.width - 3, top + y * img.height - 3,
                        left + (x + w) * img.width + 3, top + (y + h) * img.height + 3,
                        outline="#E8A200", width=self.px(3))
            return
        if self.shown:
            key = "unreadable"
        elif not self.groups:
            key = "ready" if self.folder else "start"
        elif self.view.get() != "all":
            key = "no_filter"
        else:
            key = "no_visual" if self.mode.get() == "visual" else "no_results"
        self.canvas.create_text(width // 2, height // 2, text=self.t(key), fill=self.colors["muted"],
                                font=(FONT, 11), width=width - self.px(40), justify="center")

    def show_text(self, value: str):
        value = unicodedata.normalize("NFC", value)
        self.found.configure(state="normal")
        self.found.delete("1.0", "end")
        self.found.insert("1.0", value)
        query = self.query.get() if self.mode.get() == "text" else ""
        for start, end in core.highlight_spans(query, value):
            self.found.tag_add("hit", f"1.0+{start}c", f"1.0+{end}c")
        if self.found.tag_ranges("hit"):
            self.found.see("hit.first")
        self.found.configure(state="disabled")

    # ---- actions ----

    def set_summary(self):
        self.set_status("summary", photos=len(self.groups), copies=sum(len(g) - 1 for g in self.groups),
                        broken=sum(1 for g in self.groups if g[0].error))

    def clear(self):
        if self.state[0] == "similar_to":
            self.set_summary()
        self.similar_to = None
        self.query.set("")
        self.refresh()

    def add_rule(self):
        raw = self.rules.get("1.0", "end-1c")
        updated = core.add_rule(raw, self.query.get(), self.mode.get() == "visual")
        if updated != raw:
            self.rules.delete("1.0", "end")
            self.rules.insert("1.0", updated)
            self.rules.see("1.0")
        self.set_status("rule_added")

    def open_selected(self, _event=None):
        item = self.selected()
        if item:
            os.startfile(item.path)

    def view_selected(self, _event=None):
        index = self.gallery.index
        if index is None or index >= len(self.shown):
            return

        def follow(target: int):
            if target < len(self.gallery.tiles):
                self.gallery.select(target)

        self.viewer = Viewer(self.root, self.shown, index, self.colors, self.t("viewer_hint"),
                             self.viewer_boxes, follow)

    def viewer_boxes(self, item: core.Item, width: int, height: int) -> list:
        words = self.words.get(item.path, [])
        return [(x * width - 3, y * height - 3, (x + w) * width + 3, (y + h) * height + 3)
                for x, y, w, h in core.matching_boxes(self.searched_words(), words)]

    def reveal(self):
        item = self.selected()
        if item:
            subprocess.Popen(f'explorer /select,"{os.path.normpath(item.path)}"')

    def copy_text(self):
        item = self.selected()
        if item and item.text.strip():
            self.root.clipboard_clear()
            self.root.clipboard_append(item.text)
            self.set_status("text_copied")

    def stamp(self) -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S")

    def copy_results(self):
        groups = self.chosen()
        if not groups:
            messagebox.showinfo(self.t("title"), self.t("need_search"))
            return
        try:
            planned = [("", group[0]) for group in groups]
            out, missing = core.copy_planned(planned, self.folder, self.stamp(), "_search_")
        except OSError as error:
            messagebox.showerror(self.t("copy_failed"), str(error))
            return
        self.set_status("copied", n=len(groups) - len(missing), folder=out.name)
        self.report_missing(missing)
        os.startfile(out)

    def copy_without_duplicates(self):
        """One picture from every group of identical ones, in a new folder."""
        try:
            planned = [("", group[0]) for group in self.groups]
            out, missing = core.copy_planned(planned, self.folder, self.stamp(), "_unique_")
        except OSError as error:
            messagebox.showerror(self.t("copy_failed"), str(error))
            return
        self.set_status("copied", n=len(planned) - len(missing), folder=out.name)
        self.report_missing(missing)
        os.startfile(out)

    def report_missing(self, missing: list):
        if missing:
            messagebox.showwarning(self.t("title"), self.t("missing", n=len(missing)) + "\n\n"
                                   + "\n".join(path.name for path in missing[:10]))
    def export(self):
        chosen = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                                              initialfile="photos.csv")
        if not chosen:
            return
        try:
            core.export_csv(Path(chosen), self.shown, self.folder, self.t("export_header"))
        except OSError as error:
            messagebox.showerror(self.t("export_failed"), str(error))
            return
        self.set_status("exported", name=Path(chosen).name)

    def sort(self):
        raw = self.rules.get("1.0", "end")
        rules = core.parse_rules(raw)
        items = [item for group in self.groups for item in group]
        looks = self.looks if visual.available() else None
        try:
            RULES_FILE.write_text(raw.strip() + "\n", encoding="utf-8")
            planned = core.plan_sort(items, rules, self.t("labels"), looks, self.groups,
                                     by_month=self.by_month.get())
            counts = Counter(folder for folder, _item in planned)
            lines = "\n".join(f"{folder}: {count}" for folder, count in counts.most_common())
            if not messagebox.askokcancel(self.t("confirm_title"),
                                          self.t("confirm", lines=lines, total=len(planned))):
                return
            out, missing = core.copy_planned(planned, self.folder, self.stamp())
        except OSError as error:
            messagebox.showerror(self.t("sort_failed"), str(error))
            return
        self.set_status("sorted", folder=out.name)
        self.report_missing(missing)
        os.startfile(out)


if __name__ == "__main__":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # keeps the window sharp on high-DPI screens
    except (AttributeError, OSError):
        pass
    window = tk.Tk()
    App(window)
    window.mainloop()
