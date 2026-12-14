# Photo Sorter

Finds photos and screenshots by the text in them or by what they show, and copies them into folders. Everything runs on this computer. Windows only.

![Photo Sorter](screenshot.png)

## Download

Get `PhotoSorter-windows.zip` from the Releases page, unzip it and run `PhotoSorter.exe`. No Python needed. Settings and the cache are kept in `%LOCALAPPDATA%\PhotoSorter`.

Visual search needs the model (about 790 MB). In the unzipped folder run:

```powershell
powershell -ExecutionPolicy Bypass -File .\get_model.ps1
```

Text search works without it. Turkish text is read when the Turkish language pack is installed in Windows.

## Build the exe

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

## Run from source

Double-click `start.bat`. It needs Python 3.12 and, on the first run, an internet connection to install packages. The environment goes to `%LOCALAPPDATA%\PhotoSorter\venv`.

## Use

1. **Choose folder**, then **Scan**. The last folder is scanned again when the app opens.
2. **Text in photo** searches the words found in each picture. Every word you type must appear.
3. **What the photo shows** searches by description, for example `black t-shirt`.
4. **Sort into folders** copies the photos by your rules. Originals are never changed.

Folder rules, one per line:

```
Keyboard: keyboard, redragon
Shirts: @black t-shirt
```

`@` matches what the photo shows. The first matching rule wins.

`Ctrl`+click or `Shift`+click picks several photos; `Ctrl+A` picks all. **Copy selected** copies them.

Right-click a photo for its actions. **Find similar** shows the photos that look like it. While searching text, the matching words are framed on the photo. `S`, `M`, `L` set the thumbnail size. Unexpected errors are written to `errors.log`.

Double-click or `Space` opens the large view: left and right arrows move between photos, up and down between duplicates. **Copy without duplicates** makes a folder with one of each picture.

**Also split by month** adds a month subfolder (`2026-12`) inside each folder, from the camera date or else the file date.

Shortcuts: `Ctrl+O` choose folder, `F5` scan, `Ctrl+F` search, `Esc` clear.

## Files

| File | Purpose |
|---|---|
| `app.py` | Window |
| `gallery.py` | Thumbnail grid |
| `viewer.py` | Large view |
| `core.py` | Search, duplicates, sorting, export |
| `ocr.py` | Windows OCR |
| `visual.py` | SigLIP 2 visual matching (`models\siglip2`, about 790 MB) |
| `strings.py` | English and Turkish interface texts |

Tests: `python -m pytest` (needs `pytest`).

## License

MIT for this code. The SigLIP 2 model is published by Google under Apache-2.0 and is not included.
