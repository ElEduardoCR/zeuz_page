"""Verify published desktop downloads without a session, independently of the build."""
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
import json
import tempfile
import zipfile

site = "https://www.zeuzdnc.com"
with urlopen(site + "/descargas", timeout=45) as response:
    assert response.status == 200
    page = response.read().decode("utf-8")
for item in json.loads(Path("data/downloads.json").read_text()):
    route = "/descargas/" + item["id"]
    assert f'href="{route}"' in page and item["filename"] in page
    assert "Versión " + item["version"] in page
    with urlopen(site + route + "/sha256", timeout=45) as info:
        assert info.read().decode().strip() == item["sha256"] + "  " + item["filename"]
    with tempfile.TemporaryFile() as data, urlopen(site + route, timeout=120) as download:
        print(route, download.status, download.geturl(), download.headers.get("Content-Type"), download.headers.get("Content-Disposition"), flush=True)
        assert download.status == 200 and download.geturl() == site + item["download_url"]
        assert download.headers.get_filename() == item["filename"]
        digest = sha256()
        while block := download.read(256*1024):
            data.write(block)
            digest.update(block)
        print("Descargado", route, data.tell(), digest.hexdigest(), flush=True)
        assert data.tell() == item["size_bytes"]
        assert digest.hexdigest() == item["sha256"]
        data.seek(0)
        with zipfile.ZipFile(data) as package:
            assert package.testzip() is None
            if item["id"] == "agent-windows":
                assert "ZeuzAgent/Abrir-ZeuzAgent.cmd" in package.namelist()
                assert package.read("ZeuzAgent/runtime/pythonw.exe").startswith(b"MZ")
                assert b"0.5.5" in package.read("ZeuzAgent/runtime/site-packages/zeuzagent/__init__.py")
            else:
                import plistlib
                plist = plistlib.loads(package.read("Zeuz Agent.app/Contents/Info.plist"))
                assert plist["CFBundleShortVersionString"] == item["version"]
        print("ZIP íntegro", route, flush=True)
