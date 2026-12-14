"""Large view of the photos in the current results, with their duplicates."""
import tkinter as tk

from PIL import ImageTk

from core import open_rgb


class Viewer(tk.Toplevel):
    """groups: result groups. Left/Right moves between photos, Up/Down between the copies of one.

    boxes(item, width, height) may return rectangles (x0, y0, x1, y1) to mark on the shown picture.
    """

    def __init__(self, parent, groups: list, index: int, colors: dict, hint: str, boxes=None, on_move=None):
        super().__init__(parent)
        self.groups, self.index, self.copy = groups, index, 0
        self.colors, self.hint = colors, hint
        self.boxes, self.on_move = boxes, on_move
        self.picture = None
        self.photo = None
        self.configure(bg="#111418")
        self.geometry(f"{self.winfo_screenwidth() * 4 // 5}x{self.winfo_screenheight() * 4 // 5}")
        self.caption = tk.Label(self, bg="#111418", fg="#E8EDF2", font=("Segoe UI", 11), pady=8)
        self.caption.pack(side="bottom", fill="x")
        self.canvas = tk.Canvas(self, bg="#111418", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self.draw())
        self.bind("<Left>", lambda _event: self.move(-1))
        self.bind("<Right>", lambda _event: self.move(1))
        self.bind("<Up>", lambda _event: self.swap(-1))
        self.bind("<Down>", lambda _event: self.swap(1))
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<space>", lambda _event: self.destroy())
        self.load()
        self.focus_force()

    @property
    def item(self):
        return self.groups[self.index][self.copy]

    def move(self, step: int):
        target = min(max(self.index + step, 0), len(self.groups) - 1)
        if target != self.index:
            self.index, self.copy = target, 0
            self.load()
            if self.on_move:
                self.on_move(target)

    def swap(self, step: int):
        group = self.groups[self.index]
        if len(group) > 1:
            self.copy = (self.copy + step) % len(group)
            self.load()

    def load(self):
        item = self.item
        details = [f"{self.index + 1} / {len(self.groups)}", item.path.name]
        try:
            self.picture = open_rgb(item.path)
            details.append(f"{self.picture.width} × {self.picture.height}")
            details.append(f"{item.path.stat().st_size / 1024:,.0f} KB")
        except Exception:  # unreadable or removed since the scan
            self.picture = None
        if len(self.groups[self.index]) > 1:
            details.append(f"⧉ {self.copy + 1} / {len(self.groups[self.index])}")
        self.title(item.path.name)
        self.caption.configure(text="     ".join(details) + "\n" + self.hint)
        self.draw()

    def draw(self):
        self.canvas.delete("all")
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.picture is None or width < 40 or height < 40:
            return
        picture = self.picture.copy()
        picture.thumbnail((width - 20, height - 20))
        self.photo = ImageTk.PhotoImage(picture)
        self.canvas.create_image(width // 2, height // 2, image=self.photo)
        if self.boxes:
            left, top = (width - picture.width) / 2, (height - picture.height) / 2
            for x0, y0, x1, y1 in self.boxes(self.item, picture.width, picture.height):
                self.canvas.create_rectangle(left + x0, top + y0, left + x1, top + y1, outline="#FFC400", width=3)
