"""Run from the source tree after bumping app/version.txt."""
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "app"))
import updater


def build():
    files = {name: (updater.APP / name).read_bytes() for name in sorted(updater.REQUIRED)}
    updater.validate(files, updater.VERSION)
    if sum(map(len, files.values())) > updater.LIMIT:
        raise ValueError("Gói cập nhật quá lớn.")
    path = ROOT / updater.ASSET
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr("app/" + name, data)
    print(f"Tag v{updater.VERSION}  |  {path}")


if __name__ == "__main__":
    build()
