#!/usr/bin/env python3
"""Convert a PDF to numbered PNG files and a ready-to-open Excalidraw scene."""

import argparse
import base64
import hashlib
import json
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def build_scene(pages, destination):
    now = int(time.time() * 1000)
    scene = {
        "type": "excalidraw", "version": 2, "source": "https://excalidraw.com",
        "elements": [], "files": {}, "appState": {"viewBackgroundColor": "#eeeaf7"},
    }
    y = 0
    for path in pages:
        image = path.read_bytes()
        width, height = struct.unpack(">II", image[16:24])
        file_id = hashlib.sha1(image).hexdigest()
        scene["files"][file_id] = {
            "id": file_id, "created": now, "mimeType": "image/png",
            "dataURL": "data:image/png;base64," + base64.b64encode(image).decode("ascii"),
        }
        scene["elements"].append({
            "type": "image", "id": secrets.token_urlsafe(15), "fileId": file_id,
            "status": "saved", "scale": [1, 1], "x": 0, "y": y,
            "width": width / 2, "height": height / 2, "angle": 0,
            "strokeColor": "transparent", "backgroundColor": "transparent",
            "fillStyle": "solid", "strokeWidth": 1, "strokeStyle": "solid",
            "roughness": 0, "opacity": 100, "groupIds": [], "frameId": None,
            "roundness": None, "seed": secrets.randbits(30), "version": 1,
            "versionNonce": secrets.randbits(30), "isDeleted": False,
            "boundElements": None, "updated": now, "link": None, "locked": True,
        })
        y += height / 2 + 32
    with destination.open("w", encoding="utf-8") as stream:
        json.dump(scene, stream, separators=(",", ":"))


def convert(pdf, output):
    if not shutil.which("pdftoppm"):
        raise ValueError("Установите Poppler: sudo apt install poppler-utils")
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise ValueError("Выберите существующий PDF-файл.")
    if output.exists():
        raise ValueError(f"Папка уже существует: {output}. Укажите другую через -o.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp)
        subprocess.run(["pdftoppm", "-scale-to", "2000", "-png",
                        str(pdf.resolve()), str(folder / "page")], check=True)
        pages = sorted(folder.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        if not pages:
            raise ValueError("В документе нет страниц.")
        build_scene(pages, folder / f"{pdf.stem}.excalidraw")
        folder.rename(output)
    return len(pages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", nargs="?", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="Новая папка для результатов")
    args = parser.parse_args()
    pdf = args.pdf
    if pdf is None:
        if not shutil.which("zenity"):
            parser.error("Укажите путь к PDF или установите zenity.")
        dialog = subprocess.run(["zenity", "--file-selection", "--title=Выберите PDF для доски",
                                 "--file-filter=PDF | *.pdf *.PDF"], stdout=subprocess.PIPE, text=True)
        if dialog.returncode:
            return
        pdf = Path(dialog.stdout.rstrip("\n"))
    output = args.output or pdf.with_name(f"{pdf.stem}-доска")
    try:
        count = convert(pdf, output)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        message = f"Не удалось обработать PDF: {error}"
        if not args.pdf:
            subprocess.run(["zenity", "--error", "--no-markup", "--text", message])
        sys.exit(message)
    print(f"Готово: {count} стр. → {output}")
    if not args.pdf and shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(output.resolve())])


if __name__ == "__main__":
    main()
