"""Small, versioned code updates from this project's stable GitHub releases."""
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

APP = Path(__file__).resolve().parent
REPO = "hieu2705/AutoSub"
ASSET = "AutoSub-update.zip"
VERSION = (APP / "version.txt").read_text(encoding="utf-8").strip()
API = f"https://api.github.com/repos/{REPO}/releases/latest"
LIMIT = 8 * 1024 * 1024
REQUIRED = {
    "portable_boot.py", "portable_env.py", "whisper_autosub.py", "updater.py",
    "version.txt", "job_runner.py", "job_worker.py", "subtitle_engine.py",
    "checkpoints.py", "local_translation.py", "speech_quality.py",
    "timeline_audio.py", "translation_context.py",
}


@dataclass(frozen=True)
class Release:
    version: str
    digest: str
    size: int


def version_key(value):
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", value):
        raise ValueError("Phiên bản phải có dạng 1.2.3.")
    return tuple(map(int, value.split(".")))


def fetch(url, limit):
    req = Request(url, headers={"User-Agent": f"AutoSub/{VERSION}"})
    with urlopen(req, timeout=15) as response:
        remote = urlsplit(response.geturl())
        if remote.scheme != "https" or remote.hostname not in {
            "api.github.com", "github.com", "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise ValueError("Địa chỉ tải xuống không hợp lệ.")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Dữ liệu tải xuống vượt giới hạn.")
    return data


def latest(current=VERSION):
    try:
        info = json.loads(fetch(API, 512 * 1024))
    except HTTPError as err:
        if err.code in (403, 429):
            raise RuntimeError("GitHub tạm giới hạn số lượt kiểm tra. Hãy thử lại sau.") from err
        if err.code == 404:
            raise RuntimeError("Chưa tìm thấy bản phát hành trên GitHub.") from err
        raise
    tag = info["tag_name"]
    if info.get("draft") or info.get("prerelease"):
        return None
    if not tag.startswith("v"):
        raise ValueError("Thẻ phiên bản trên GitHub không hợp lệ.")
    version = tag[1:]
    if version_key(version) <= version_key(current):
        return None
    for item in info["assets"]:
        if item["name"] == ASSET and item["state"] == "uploaded":
            digest = item.get("digest") or ""
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or not 0 < item["size"] <= LIMIT:
                raise ValueError("Gói cập nhật thiếu mã SHA-256 hoặc sai kích thước.")
            return Release(version, digest[7:], item["size"])
    raise ValueError(f"Bản {tag} chưa có gói {ASSET}.")


def validate(files, version):
    version_key(version)
    if not REQUIRED.issubset(files) or files["version.txt"].decode("utf-8").strip() != version:
        raise ValueError("Gói cập nhật thiếu tệp hoặc không khớp phiên bản.")
    for name, data in files.items():
        if name == "version.txt":
            continue
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}\.py", name) or Path(name).is_reserved():
            raise ValueError("Tên tệp cập nhật không hợp lệ.")
        compile(data, name, "exec", dont_inherit=True)


def download(release):
    version_key(release.version)
    url = f"https://github.com/{REPO}/releases/download/v{release.version}/{ASSET}"
    data = fetch(url, release.size)
    if len(data) != release.size or hashlib.sha256(data).hexdigest() != release.digest:
        raise ValueError("Tệp tải về bị lỗi hoặc không đúng mã SHA-256.")
    files = {}
    with ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 100 or sum(m.file_size for m in members) > LIMIT:
            raise ValueError("Gói cập nhật quá lớn.")
        for member in members:
            name = member.filename.removeprefix("app/")
            if member.filename != "app/" + name or name in files:
                raise ValueError("Cấu trúc gói cập nhật không hợp lệ.")
            files[name] = archive.read(member)
    validate(files, release.version)
    return files


def install(files, version, app=APP):
    """Stage on the same volume and replace only code files. Commit version last."""
    validate(files, version)
    if version_key(version) <= version_key((app / "version.txt").read_text().strip()):
        raise ValueError("Phiên bản đã cài bằng hoặc mới hơn gói cập nhật.")
    parent = app.parent / "data" / "updates"
    parent.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="backup-", dir=parent))
    pending = base / "pending"
    pending.mkdir()
    names = sorted(files, key=lambda name: name == "version.txt")
    changed = []
    try:
        for name in names:
            target = app / name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise ValueError(f"Không thể thay thế {name}.")
            if target.exists():
                shutil.copy2(target, base / name)
            (pending / name).write_bytes(files[name])
        for name in names:
            os.replace(pending / name, app / name)
            changed.append(name)
    except Exception as err:
        failures = []
        for name in reversed(changed):
            try:
                if (base / name).is_file():
                    os.replace(base / name, app / name)
                else:
                    (app / name).unlink(missing_ok=True)
            except OSError:
                failures.append(name)
        if failures:
            raise RuntimeError(f"Cần khôi phục {', '.join(failures)} từ {base}") from err
        raise
    finally:
        shutil.rmtree(pending, ignore_errors=True)
    return base
