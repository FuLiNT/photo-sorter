"""Grid of thumbnails, navigated with keyboard and mouse."""
import tkinter as tk
from tkinter import ttk


def columns_for(width: int, tile: int) -> int:
    return max(1, width // tile)


def step(index: int, key: str, columns: int, count: int) -> int:
    if key == "Home":
        return 0
    if key == "End":
        return count - 1
    if key == "Up":
        return index - columns if index >= columns else index
    if key == "Down":
        # If the last row is short, Down goes to the last tile.
        same_row = index // columns == (count - 1) // columns
        return index if same_row else min(index + columns, count - 1)
    return min(max(index + {"Left": -1, "Right": 1}.get(key, 0), 0), count - 1)


def pick(selected: set, anchor: int, index: int, ctrl: bool, shift: bool) -> tuple[set, int]:
    """New selection and anchor after clicking tile `index`."""
    if shift:
        return set(range(min(anchor, index), max(anchor, index) + 1)), anchor
    if ctrl:
        return selected ^ {index}, index
    return {index}, index


def visible(top: float, height: int, row: int, columns: int, count: int) -> range:
    """Indexes of the tiles in the rows that are on screen."""
    first = max(int(top // row), 0) * columns
    last = -int(-(top + height) // row) * columns
    return range(min(first, count), min(last, count))


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    tail = (limit - 1) // 2
    return text[: limit - 1 - tail] + "…" + text[-tail:]


class Gallery(ttk.Frame):
    """tiles: list of (image, name, badge). index: selected tile or None."""

    def __init__(self, parent, colors: dict, scale: float, on_select, on_open, on_menu=None, thumb: int = 128):
        super().__init__(parent)
        self.colors, self.scale = colors, scale
        self.on_select, self.on_open, self.on_menu = on_select, on_open, on_menu
        self.hover: int | None = None
        self.tiles: list[tuple] = []
        self.index: int | None = None
        self.selected: set[int] = set()
        self.anchor = 0
        self.columns = 1
        self.thumb = int(thumb * scale)
        self.tile_width, self.tile_height = self.thumb + int(22 * scale), self.thumb + int(38 * scale)
        self.canvas = tk.Canvas(self, bg=colors["paper"], highlightthickness=int(scale), takefocus=True,
                                highlightbackground=colors["table"], highlightcolor=colors["accent"],
                                width=1, height=1, yscrollincrement=int(24 * scale))
        scroll = ttk.Scrollbar(self, command=self.canvas.yview)

        def scrolled(first, last):
            scroll.set(first, last)
            self.paint()  # only the rows on screen exist on the canvas

        self.canvas.configure(yscrollcommand=scrolled)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self.draw())
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Control-Button-1>", lambda event: self._click(event, ctrl=True))
        self.canvas.bind("<Shift-Button-1>", lambda event: self._click(event, shift=True))
        self.canvas.bind("<Control-a>", self._all)
        self.canvas.bind("<Button-3>", self._menu)
        self.canvas.bind("<Motion>", lambda event: self._hover(self._at(event)))
        self.canvas.bind("<Leave>", lambda _event: self._hover(None))
        self.canvas.bind("<Double-Button-1>", self._double)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Return>", lambda _event: self.on_open())
        for key in ("Left", "Right", "Up", "Down", "Home", "End"):
            self.canvas.bind(f"<{key}>", self._key)

    def show(self, tiles: list, index: int | None):
        self.tiles, self.index = tiles, index
        self.selected = set() if index is None else {index}
        self.anchor = index or 0
        self.canvas.yview_moveto(0)
        self.draw()
        self.see()

    def draw(self):
        """Lays the grid out again (size or content changed), then paints it."""
        width = self.canvas.winfo_width()
        self.columns = columns_for(width, self.tile_width)
        rows = -(-len(self.tiles) // self.columns)
        height = max(rows * self.tile_height, self.canvas.winfo_height())
        self.canvas.configure(scrollregion=(0, 0, width, height))
        self.paint()

    def paint(self):
        canvas, c = self.canvas, self.colors
        canvas.delete("all")
        cell = canvas.winfo_width() / self.columns
        pad = int(6 * self.scale)
        shown = visible(canvas.canvasy(0), canvas.winfo_height(), self.tile_height, self.columns, len(self.tiles))
        for number in shown:
            image, name, badge = self.tiles[number]
            row, column = divmod(number, self.columns)
            left, top = column * cell, row * self.tile_height
            middle = left + cell / 2
            selected = number in self.selected
            if selected:
                canvas.create_rectangle(left + pad / 2, top + pad / 2, left + cell - pad / 2,
                                        top + self.tile_height - pad / 2, fill=c["accent"], width=0)
            elif number == self.hover:
                canvas.create_rectangle(left + pad / 2, top + pad / 2, left + cell - pad / 2,
                                        top + self.tile_height - pad / 2, fill=c["table"], width=0)
            if image:
                canvas.create_image(middle, top + pad + self.thumb / 2 + self.scale, image=image)
            canvas.create_text(middle, top + self.tile_height - 17 * self.scale, text=shorten(name, max(10, self.thumb // int(7 * self.scale))),
                               fill="#FFFFFF" if selected else c["ink"], font=("Segoe UI", 9))
            if badge:
                text = canvas.create_text(left + cell - 2 * pad, top + 2 * pad, text=badge, anchor="ne",
                                          fill=c["ink"], font=("Segoe UI", 9, "bold"))
                x0, y0, x1, y1 = canvas.bbox(text)
                box = canvas.create_rectangle(x0 - pad, y0 - 1, x1 + pad, y1 + 1, fill=c["marker"], width=0)
                canvas.tag_raise(text, box)
    def see(self):
        """Scrolls to the selected tile if it is out of view."""
        if self.index is None or self.canvas.winfo_height() <= 1:
            return
        total = float(self.canvas.cget("scrollregion").split()[3])
        top = self.index // self.columns * self.tile_height
        first, last = self.canvas.yview()
        if top < first * total:
            self.canvas.yview_moveto(top / total)
        elif top + self.tile_height > last * total:
            self.canvas.yview_moveto((top + self.tile_height - self.canvas.winfo_height()) / total)

    def select(self, index: int, ctrl: bool = False, shift: bool = False):
        self.selected, self.anchor = pick(self.selected, self.anchor, index, ctrl, shift)
        self.index = index
        self.paint()
        self.see()
        self.on_select()

    def _hover(self, number: int | None):
        if number != self.hover:
            self.hover = number
            self.canvas.configure(cursor="hand2" if number is not None else "")
            self.paint()

    def _menu(self, event):
        self.canvas.focus_set()
        number = self._at(event)
        if number is None or not self.on_menu:
            return
        if number not in self.selected:  # keep a multi-selection that was right-clicked
            self.select(number)
        self.on_menu(event.x_root, event.y_root)

    def _all(self, _event=None):
        self.selected = set(range(len(self.tiles)))
        self.paint()
        self.on_select()
        return "break"
    def _at(self, event) -> int | None:
        cell = self.canvas.winfo_width() / self.columns
        column = int(self.canvas.canvasx(event.x) // cell)
        number = int(self.canvas.canvasy(event.y) // self.tile_height) * self.columns + column
        return number if 0 <= column < self.columns and 0 <= number < len(self.tiles) else None

    def _click(self, event, ctrl: bool = False, shift: bool = False):
        self.canvas.focus_set()
        number = self._at(event)
        if number is not None:
            self.select(number, ctrl, shift)

    def _double(self, event):
        if self._at(event) is not None:
            self.on_open()

    def _wheel(self, event):
        first, last = self.canvas.yview()
        if first > 0 or last < 1:
            self.canvas.yview_scroll(-int(event.delta / 120) * 3, "units")

    def _key(self, event):
        if self.tiles:
            self.select(step(self.index or 0, event.keysym, self.columns, len(self.tiles)))
        return "break"
