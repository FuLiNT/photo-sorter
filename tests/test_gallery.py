import gallery


def test_columns_fit_the_width_and_never_drop_to_zero():
    assert gallery.columns_for(500, 160) == 3
    assert gallery.columns_for(100, 160) == 1
    assert gallery.columns_for(1, 160) == 1


def test_arrow_keys_move_inside_the_grid():
    # 7 tiles, 3 columns
    assert gallery.step(0, "Right", 3, 7) == 1
    assert gallery.step(0, "Left", 3, 7) == 0
    assert gallery.step(1, "Down", 3, 7) == 4
    assert gallery.step(5, "Down", 3, 7) == 6
    assert gallery.step(6, "Down", 3, 7) == 6
    assert gallery.step(4, "Up", 3, 7) == 1
    assert gallery.step(1, "Up", 3, 7) == 1
    assert gallery.step(6, "Right", 3, 7) == 6
    assert gallery.step(4, "Home", 3, 7) == 0
    assert gallery.step(0, "End", 3, 7) == 6


def test_caption_is_shortened_from_the_middle():
    assert gallery.shorten("kisa.png", 18) == "kisa.png"
    long = gallery.shorten("Ekran goruntusu 2026-12-13 154233.png", 18)
    assert len(long) == 18 and long.startswith("Ekran") and long.endswith(".png") and "…" in long


def test_click_ctrl_click_and_shift_click_selection():
    assert gallery.pick({1}, 1, 3, ctrl=False, shift=False) == ({3}, 3)
    assert gallery.pick({1}, 1, 3, ctrl=True, shift=False) == ({1, 3}, 3)
    assert gallery.pick({1, 3}, 3, 3, ctrl=True, shift=False) == ({1}, 3)
    assert gallery.pick({1}, 1, 3, ctrl=False, shift=True) == ({1, 2, 3}, 1)
    assert gallery.pick({5}, 5, 3, ctrl=False, shift=True) == ({3, 4, 5}, 5)


def test_only_rows_in_view_are_drawn():
    assert list(gallery.visible(top=0, height=400, row=166, columns=3, count=3000)) == list(range(0, 9))
    assert list(gallery.visible(top=166 * 100, height=170, row=166, columns=3, count=3000)) == list(range(300, 306))
    assert list(gallery.visible(top=0, height=400, row=166, columns=3, count=2)) == [0, 1]
    # An empty grid can report a position above the top.
    assert list(gallery.visible(top=-1, height=400, row=166, columns=3, count=0)) == []