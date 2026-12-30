"""Prepare the static Agent downloads, verifying each ZIP before publishing it."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://raw.githubusercontent.com/ElEduardoCR/zeuzagent"


def fetch(url, path):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=40) as response, path.open("wb") as output:
                shutil.copyfileobj(response, output)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def prepare(item, download=fetch):
    if not item.get("asset_commit"):
        return
    revision = item["asset_commit"]
    name = item["filename"]
    if not re.fullmatch("[0-9a-f]{40}", revision) or not re.fullmatch(r"ZeuzAgent-[A-Za-z0-9.-]+\.zip", name):
        raise ValueError("Referencia de descarga inválida")
    if item["download_url"] != "/archivos/" + name:
        raise ValueError("Ruta de descarga inválida")
    directory = ROOT / "public" / "archivos"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / name
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        partial = Path(scratch) / name
        part = Path(scratch) / "part"
        with partial.open("wb") as output:
            for key in item["asset_files"]:
                if not re.fullmatch(r"[A-Za-z0-9.-]+", key) or key.startswith("."):
                    raise ValueError("Nombre de archivo inválido")
                download(f"{ORIGIN}/{revision}/downloads/{key}", part)
                with part.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
        if partial.stat().st_size != item["size_bytes"]:
            raise ValueError(f"Tamaño incorrecto para {name}")
        digest = hashlib.sha256(partial.read_bytes()).hexdigest()
        if digest != item["sha256"]:
            raise ValueError(f"SHA-256 incorrecto para {name}")
        with ZipFile(partial) as archive:
            if archive.testzip() is not None:
                raise ValueError(f"ZIP dañado para {name}")
        partial.replace(destination)
        # Flask's public file list can be captured before the build command.
        # Emit generated archives directly into the Build Output API as well.
        if os.environ.get("VERCEL") == "1":
            static = ROOT / ".vercel" / "output" / "static" / "archivos"
            static.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(destination, static / name)
            print(f"CDN {static / name}", flush=True)
        print(f"Verificado {name} {destination.stat().st_size} {digest}", flush=True)


if __name__ == "__main__":
    for entry in json.loads((ROOT / "data/downloads.json").read_text(encoding="utf-8")):
        prepare(entry)
