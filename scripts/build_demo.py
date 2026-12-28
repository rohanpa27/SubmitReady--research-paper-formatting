"""Assemble the static demo into _site/.    python -m scripts.build_demo"""
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"


def build() -> Path:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    for name in ("index.html", "demo.js"):
        shutil.copy(ROOT / "demo" / name, OUT / name)
    for name in ("style.css", "app.js", "statements.js"):
        shutil.copy(ROOT / "app" / "static" / name, OUT / name)
    shutil.copytree(ROOT / "app" / "static" / "fonts", OUT / "fonts", dirs_exist_ok=True)
    # only what the app needs to run: no tests, notes or settings
    with zipfile.ZipFile(OUT / "app.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((ROOT / "app").rglob("*")):
            if path.is_file() and path.suffix in (".py", ".html", ".json", ".css", ".js"):
                archive.write(path, path.relative_to(ROOT))
        archive.write(ROOT / "scripts" / "__init__.py", "scripts/__init__.py")
        archive.write(ROOT / "scripts" / "make_sample.py", "scripts/make_sample.py")
        archive.write(ROOT / "demo" / "bridge.py", "bridge.py")
    (OUT / ".nojekyll").touch()
    return OUT


if __name__ == "__main__":
    print(build())
