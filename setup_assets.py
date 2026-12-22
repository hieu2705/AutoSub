"""Fetch models and FFmpeg for a fresh Windows install from source."""
import hashlib
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
WHISPER = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
WHISPER_COMMIT = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
M2M_COMMIT = "55c2e61bbf05dfb8d7abccdc3fae6fc8512fd636"
FFMPEG = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


def install_ffmpeg():
    dest = ROOT / "ffmpeg" / "bin"
    names = ("ffmpeg.exe", "ffprobe.exe")
    if all((dest / name).is_file() for name in names):
        return
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        archive = Path(tmp) / "ffmpeg.zip"
        with urlopen(FFMPEG + ".sha256", timeout=40) as req:
            expected = req.read(256).decode("ascii").split()[0].lower()
        with urlopen(FFMPEG, timeout=90) as req, archive.open("wb") as out:
            shutil.copyfileobj(req, out)
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise RuntimeError("Mã SHA-256 của FFmpeg không khớp. Hãy chạy lại trình cài đặt.")
        with ZipFile(archive) as z:
            for name in names:
                entry, = [n for n in z.namelist() if n.endswith("/bin/" + name)]
                staged = Path(tmp) / name
                with z.open(entry) as src, staged.open("wb") as out:
                    shutil.copyfileobj(src, out)
                staged.replace(dest / name)


def install_models():
    from huggingface_hub import snapshot_download
    models = ROOT / "models"
    snapshot = Path(snapshot_download(
        WHISPER, revision=WHISPER_COMMIT, cache_dir=models / "hub", token=False,
        allow_patterns=["config.json", "model.bin", "preprocessor_config.json",
                        "tokenizer.json", "vocabulary.json"]))
    # faster-whisper resolves 'turbo' via the cached main ref when offline.
    ref = snapshot.parents[1] / "refs" / "main"
    ref.parent.mkdir(exist_ok=True)
    ref.write_text(WHISPER_COMMIT, encoding="ascii")
    snapshot_download(
        "facebook/m2m100_418M", revision=M2M_COMMIT, token=False,
        local_dir=models / "translation",
        allow_patterns=["*.json", "pytorch_model.bin", "sentencepiece.bpe.model"])


if __name__ == "__main__":
    print("Đang chuẩn bị FFmpeg và ffprobe…")
    install_ffmpeg()
    print("Đang tải Whisper turbo và M2M100…")
    install_models()
