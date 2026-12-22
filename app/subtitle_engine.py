# -*- coding: utf-8 -*-
"""Lõi xử lý: Whisper (word timestamps) -> cue chuẩn -> (dịch) -> ghi SRT/VTT/TXT.

Không import wx ở đây nên test được độc lập với giao diện.
"""
import math
import tempfile
from contextlib import contextmanager
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed

# ----------------------------------------------------------------------------
# Hằng số
# ----------------------------------------------------------------------------
LANGUAGES = [
    ("en", "English"), ("vi", "Vietnamese"), ("pt", "Portuguese"), ("es", "Spanish"),
    ("fr", "French"), ("de", "German"), ("it", "Italian"), ("ru", "Russian"),
    ("ja", "Japanese"), ("ko", "Korean"), ("zh", "Chinese"), ("th", "Thai"),
    ("id", "Indonesian"), ("ms", "Malay"), ("hi", "Hindi"), ("ar", "Arabic"),
    ("tr", "Turkish"), ("nl", "Dutch"), ("pl", "Polish"), ("uk", "Ukrainian"),
    ("cs", "Czech"), ("sv", "Swedish"), ("da", "Danish"), ("fi", "Finnish"),
    ("no", "Norwegian"), ("el", "Greek"), ("he", "Hebrew"), ("hu", "Hungarian"),
    ("ro", "Romanian"), ("bg", "Bulgarian"), ("fa", "Persian"), ("bn", "Bengali"),
    ("ta", "Tamil"), ("ur", "Urdu"), ("tl", "Tagalog"), ("ca", "Catalan"),
    ("sk", "Slovak"), ("hr", "Croatian"), ("sr", "Serbian"), ("lt", "Lithuanian"),
    ("lv", "Latvian"), ("km", "Khmer"), ("lo", "Lao"), ("my", "Burmese"),
]
LANGUAGES.sort(key=lambda item: item[1].casefold())
CJK = {"zh", "ja", "th", "lo", "km", "my"}          # ngôn ngữ không có dấu cách giữa từ
GOOGLE_CODE = {"zh": "zh-CN", "he": "iw"}            # mã khác nhau giữa Whisper và Google

MEDIA_EXTS = {
    ".3gp", ".3g2", ".aa", ".aac", ".aax", ".act", ".aiff", ".aif", ".amr", ".ape", ".au",
    ".awb", ".dct", ".dss", ".dvf", ".flac", ".gsm", ".m4a", ".m4b", ".m4p", ".mmf", ".mp3",
    ".mpc", ".msv", ".ogg", ".opus", ".ra", ".sln", ".tta", ".vox", ".wav", ".wma", ".wv",
    ".webm", ".mkv", ".flv", ".vob", ".ogv", ".avi", ".mov", ".wmv", ".rm", ".rmvb", ".asf",
    ".amv", ".mp4", ".mpg", ".mpeg", ".m4v", ".svi", ".mxf", ".roq", ".nsv", ".ts", ".m2ts",
}

SENT_END = re.compile(r"[.!?…。！？]+[\"'»”’)\]]*$")
CLAUSE_END = re.compile(r"[,;:،、，；：]+[\"'»”’)\]]*$")


# Chế độ chạy. batch>1 = xử lý nhiều đoạn 30s song song (nhanh nhưng đốt GPU mạnh hơn).
PRESETS = {
    "fast":     dict(batch=16, beam=1, compute="int8_float16"),
    "balanced": dict(batch=8,  beam=5, compute="int8_float16"),
    "accurate": dict(batch=1,  beam=5, compute="float16"),
    "eco":      dict(batch=1,  beam=1, compute="int8_float16"),
}
PRESET_LABELS = [
    ("fast", "Nhanh nhất"),
    ("balanced", "Cân bằng (khuyên dùng)"),
    ("accurate", "Chuẩn nhất (chậm hơn)"),
    ("eco", "Tiết kiệm GPU"),
]


class Cancelled(Exception):
    pass


def natural_key(s):
    """Khoá sắp xếp A→Z tự nhiên: không phân biệt hoa/thường, bỏ dấu (á=a, đ=d), số xếp theo giá trị (2 < 10)."""
    s = unicodedata.normalize("NFKD", s.casefold())
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).replace("đ", "d")
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def fmt_dur(sec):
    sec = float(sec)
    if sec < 60:
        return "%.1fs" % sec
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return "%dh%02dm%02ds" % (h, m, s) if h else "%dm%02ds" % (m, s)


# ----------------------------------------------------------------------------
# Tiện ích hệ thống
# ----------------------------------------------------------------------------
def app_dir():
    return os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, "frozen", False) else __file__))


def ensure_ffmpeg():
    """Whisper gọi ffmpeg để đọc audio. Tìm trong PATH, hoặc thư mục ffmpeg\\bin cạnh tool."""
    if shutil.which("ffmpeg"):
        return True
    base = app_dir()
    for cand in (base, os.path.join(base, "ffmpeg"), os.path.join(base, "ffmpeg", "bin"), os.path.join(base, "bin")):
        if os.path.isfile(os.path.join(cand, "ffmpeg.exe")) or os.path.isfile(os.path.join(cand, "ffmpeg")):
            os.environ["PATH"] = cand + os.pathsep + os.environ.get("PATH", "")
            return True
    from setup_runtime import find_ffmpeg
    return find_ffmpeg()


def suggest_model():
    """Có card NVIDIA -> turbo (gần bằng large-v3, nhanh gấp nhiều lần, nhẹ VRAM); không có -> small."""
    try:
        subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=4, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "turbo"
    except Exception:
        return "small"


def scan_media(paths):
    """Nhận list file/thư mục, trả về list file media (đệ quy thư mục), không trùng."""
    seen, result = set(), []

    def add(p):
        p = os.path.normpath(os.path.abspath(p))
        if p not in seen and os.path.splitext(p)[1].lower() in MEDIA_EXTS:
            seen.add(p)
            result.append(p)

    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs.sort()
                for f in files:
                    add(os.path.join(root, f))
        elif os.path.isfile(p):
            add(p)
    result.sort(key=lambda x: (natural_key(os.path.basename(x)), natural_key(x)))
    return result


# ----------------------------------------------------------------------------
# Chia cue (phần quyết định chất lượng sub)
# ----------------------------------------------------------------------------
def collect_words(result):
    """Lấy list từ có timestamp từ kết quả Whisper. Nếu không có word-level thì dùng segment."""
    words = []
    for seg in result.get("segments", []):
        ws = seg.get("words") or []
        if ws:
            for w in ws:
                t = w.get("word", "")
                if not t.strip():
                    continue
                s, e = float(w["start"]), float(w["end"])
                words.append({"text": t, "start": s, "end": max(e, s)})
        elif seg.get("text", "").strip():
            words.append({"text": " " + seg["text"].strip(), "start": float(seg["start"]), "end": float(seg["end"])})
    words.sort(key=lambda w: w["start"])
    return words


def _join(ws, cjk):
    text = "".join(w["text"] for w in ws)
    return re.sub(r"\s+", " ", text).strip()


def _split_group(ws, max_chars, max_dur, cjk):
    """Chia 1 câu (list từ) thành n cue CÂN BẰNG; ưu tiên cắt sau dấu phẩy / chỗ ngắt hơi."""
    full = len(_join(ws, cjk))
    dur = ws[-1]["end"] - ws[0]["start"]
    n0 = max(math.ceil(full / float(max_chars)), math.ceil(dur / max_dur), 1)
    if n0 == 1:
        return [ws]
    cum = [len(_join(ws[:i + 1], cjk)) for i in range(len(ws))]
    for n in range(n0, len(ws) + 1):
        cuts, prev = [], -1
        for k in range(1, n):
            target = full * k / float(n)
            best, best_score = None, None
            min_part = 0.25 * max_chars
            pstart = cum[prev] if prev >= 0 else 0
            rng = list(range(prev + 1, len(ws) - (n - k)))
            ok = [i for i in rng if cum[i] - pstart >= min_part and full - cum[i] >= min_part * (n - k)]
            for i in (ok or rng):
                score = abs(cum[i] - pstart - (target - pstart))
                if CLAUSE_END.search(ws[i]["text"].strip()):
                    score -= 0.30 * max_chars
                gap = ws[i + 1]["start"] - ws[i]["end"]
                if gap > 0.3:
                    score -= min(gap, 1.0) * 0.30 * max_chars
                if best_score is None or score < best_score:
                    best, best_score = i, score
            if best is None:
                break
            cuts.append(best)
            prev = best
        if len(cuts) != n - 1:
            continue
        bounds = [-1] + cuts + [len(ws) - 1]
        chunks = [ws[bounds[j] + 1:bounds[j + 1] + 1] for j in range(n)]
        if all(len(_join(c, cjk)) <= max_chars and c[-1]["end"] - c[0]["start"] <= max_dur for c in chunks):
            return chunks
    return [[w] for w in ws]


def build_cues(words, max_chars, max_dur=7.0, gap_break=0.8, min_sentence=14, cjk=False):
    """Words -> cue. Bước 1: tách theo câu / khoảng lặng. Bước 2: gộp câu quá ngắn vào câu sau.
    Bước 3: câu nào dài quá thì chia cân bằng (không để cue cụt)."""
    groups, cur = [], []          # (words, hard_end)
    for w in words:
        if cur and w["start"] - cur[-1]["end"] > gap_break:
            groups.append((cur, True))
            cur = []
        cur.append(w)
        if SENT_END.search(w["text"].strip()):
            groups.append((cur, False))
            cur = []
    if cur:
        groups.append((cur, True))

    merged, acc = [], []
    for ws, hard in groups:
        if acc and ws[0]["start"] - acc[-1]["end"] > gap_break:
            merged.append(acc)
            acc = []
        acc = acc + ws
        if hard or len(_join(acc, cjk)) >= min_sentence:
            merged.append(acc)
            acc = []
    if acc:
        merged.append(acc)

    cues = []
    for ws in merged:
        for chunk in _split_group(ws, max_chars, max_dur, cjk):
            cues.append({"start": chunk[0]["start"], "end": chunk[-1]["end"], "text": _join(chunk, cjk)})
    return cues


def merge_orphans(cues, max_chars, max_dur=7.0, min_len=10, cjk=False):
    """Cue quá ngắn (1-2 từ lẻ loi) thì gộp vào cue trước nếu còn vừa."""
    out = []
    sep = "" if cjk else " "
    for c in cues:
        if (out and len(c["text"]) < min_len and c["start"] - out[-1]["end"] < 0.6
                and len(out[-1]["text"]) + len(sep) + len(c["text"]) <= max_chars
                and c["end"] - out[-1]["start"] <= max_dur):
            out[-1] = {"start": out[-1]["start"], "end": c["end"], "text": out[-1]["text"] + sep + c["text"]}
        else:
            out.append(dict(c))
    return out


def polish_timing(cues, min_dur=0.8, tail=0.2, min_gap=0.04):
    """Kéo dài đuôi cue chút cho dễ đọc, đảm bảo tối thiểu min_dur, không chồng cue sau."""
    for i, c in enumerate(cues):
        nxt = cues[i + 1]["start"] if i + 1 < len(cues) else None
        end = max(c["end"] + tail, c["start"] + min_dur)
        if nxt is not None:
            end = min(end, nxt - min_gap)
        c["end"] = end if end > c["start"] + 0.1 else max(c["end"], c["start"] + 0.1)
    return cues


def wrap_text(text, width, cjk=False):
    """Ngắt dòng cân đối (không để dòng 1 dài dòng 2 cụt)."""
    text = text.strip()
    if len(text) <= width:
        return text
    n = math.ceil(len(text) / width)
    if cjk:
        size = math.ceil(len(text) / n)
        return "\n".join(text[i:i + size] for i in range(0, len(text), size))
    import textwrap
    return "\n".join(textwrap.wrap(text, width=width, break_long_words=True, break_on_hyphens=False))


# ----------------------------------------------------------------------------
# Ghi file
# ----------------------------------------------------------------------------
def fit_cues(cues, width, max_lines, max_dur):
    """Split expanded translations into readable cues without changing total time."""
    out = []
    for cue in cues:
        lines = wrap_text(cue["text"], width).splitlines()
        blocks = [" ".join(lines[i:i + max_lines]) for i in range(0, len(lines), max_lines)]
        duration = max(0.001, cue["end"] - cue["start"])
        if len(blocks) == 1 and duration > max_dur:
            import textwrap
            blocks = textwrap.wrap(blocks[0], max(1, math.ceil(len(blocks[0]) / math.ceil(duration / max_dur))))
        weight = sum(len(t) for t in blocks) or 1
        cursor = cue["start"]
        for j, text in enumerate(blocks):
            end = cue["end"] if j == len(blocks) - 1 else cursor + duration * len(text) / weight
            out.append(dict(start=cursor, end=end, text=text))
            cursor = end
    return out


def fmt_ts(t, vtt=False):
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d%s%03d" % (h, m, s, "." if vtt else ",", ms)


@contextmanager
def atomic_text(path, **kwargs):
    fd, tmp = tempfile.mkstemp(prefix=".autosub-", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w", **kwargs) as stream:
            yield stream
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_outputs(base, cues, formats, width, cjk=False):
    """base = đường dẫn không đuôi (vd D:\\v\\clip.pt). Trả về list file đã ghi."""
    written = []
    if "srt" in formats:
        p = base + ".srt"
        with atomic_text(p, encoding="utf-8", newline="\r\n") as f:
            for i, c in enumerate(cues, 1):
                f.write("%d\n%s --> %s\n%s\n\n" % (i, fmt_ts(c["start"]), fmt_ts(c["end"]), wrap_text(c["text"], width, cjk)))
        written.append(p)
    if "vtt" in formats:
        p = base + ".vtt"
        with atomic_text(p, encoding="utf-8", newline="\n") as f:
            f.write("WEBVTT\n\n")
            for c in cues:
                f.write("%s --> %s\n%s\n\n" % (fmt_ts(c["start"], True), fmt_ts(c["end"], True), wrap_text(c["text"], width, cjk)))
        written.append(p)
    if "txt" in formats:
        p = base + ".txt"
        with atomic_text(p, encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(c["text"] for c in cues) + "\n")
        written.append(p)
    return written


# ----------------------------------------------------------------------------
# Dịch (Google, qua deep-translator) – giữ nguyên timestamp
# Gộp nhiều cue vào 1 lần gọi (ngăn cách bằng xuống dòng) để nhanh gấp nhiều lần; nếu Google làm
# lệch số dòng thì tự rơi về dịch từng cue cho phần đó.
# ----------------------------------------------------------------------------
def translate_texts(texts, src, dst, progress=None, cancel=None, workers=3, chunk_chars=1800, cache=None, log=None):
    import requests
    s = "auto" if src in (None, "auto") else GOOGLE_CODE.get(src, src)
    d = GOOGLE_CODE.get(dst, dst)
    fails = [0]
    network_failed=threading.Event()

    def call(t):
        for attempt in range(3):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if network_failed.is_set(): return None
            try:
                with requests.get("https://translate.googleapis.com/translate_a/single",
                                  params={"client":"gtx","sl":s,"tl":d,"dt":"t","q":t}, timeout=(3, 8)) as response:
                    response.raise_for_status()
                    data=response.json()
                    return ''.join(item[0] for item in data[0] if item and item[0]).strip() or None
            except Cancelled:
                raise
            except Exception:
                if cancel is not None:
                    if cancel.wait(0.8 * (attempt + 1)):
                        raise Cancelled()
                else:
                    time.sleep(0.8 * (attempt + 1))
        network_failed.set()
        return None

    def one(t):
        r = call(t)
        if r is None:
            raise RuntimeError("Dịch thất bại sau 3 lần thử. Kiểm tra mạng rồi chạy lại; không xuất bản dịch lẫn tiếng nguồn.")
        return r

    def do_chunk(items):
        if len(items) > 1:
            out = call("\n".join(t for _, t in items))
            if out is not None:
                parts = out.split("\n")
                if len(parts) == len(items):
                    if all(p.strip() for p in parts):
                        return [(i,p.strip()) for (i,t),p in zip(items,parts)]
        return [(i, one(t)) for i, t in items]

    from speech_quality import is_marker, is_suspect, UNTRANSLATED
    from translation_context import dialogue_override
    results=list(texts)
    keys=[('translation-google-v61',src,dst,t) for t in texts]
    chunks, cur, size = [], [], 0
    for i, t in enumerate(texts):
        corrected = dialogue_override(texts, i, src, dst, log)
        if corrected is not None:
            results[i] = corrected
            continue
        cached=cache.get(keys[i]) if cache else None
        if cached and not is_suspect(cached) and not (dst=='vi' and re.search(r'[\u3400-\u9fff]',cached)):
            results[i]=cached
            continue
        if is_marker(t):
            continue
        if is_suspect(t):
            results[i]=UNTRANSLATED
            continue
        t = t.replace("\n", " ")
        if cur and size + len(t) + 1 > chunk_chars:
            chunks.append(cur)
            cur, size = [], 0
        cur.append((i, t))
        size += len(t) + 1
    if cur:
        chunks.append(cur)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(do_chunk, c) for c in chunks]
        for n, f in enumerate(as_completed(futs), 1):
            for i, t in f.result():
                if is_suspect(t) or (dst=='vi' and re.search(r'[\u3400-\u9fff]',t)):
                    if log: log('Cần kiểm tra câu %d: bản dịch còn ký tự nguồn hoặc lặp bất thường.'%(i+1))
                    t=UNTRANSLATED
                results[i] = t
                if cache and not is_marker(t): cache.put(keys[i],t)
            if progress:
                progress(n / float(len(futs)))
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if progress: progress(1)
    return results, fails[0]


# ----------------------------------------------------------------------------
# Engine: faster-whisper (nhanh, nhẹ VRAM) hoặc openai-whisper (bản gốc) làm dự phòng
# ----------------------------------------------------------------------------
class Engine:
    def __init__(self, log=None):
        self.log = log or (lambda m: None)
        self.backend = None
        self.fw = None            # faster_whisper.WhisperModel
        self.fw_batched = None    # BatchedInferencePipeline (tạo khi cần)
        self.model = None         # openai whisper model
        self.model_key = None
        self.device = "cpu"
        self.preset = dict(PRESETS["balanced"])
        self.cancel = threading.Event()
        self._dll_handles = []
        self.voice_engine = None
        self.local_translator = None

    # -- model ---------------------------------------------------------------
    def unload(self):
        """Nhả model khỏi VRAM."""
        if self.voice_engine is not None:
            close = getattr(self.voice_engine, 'close', None)
            if close:
                close()
        self.fw = self.fw_batched = self.model = None
        self.model_key = None
        self.local_translator = None
        self.voice_engine = None
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def load_model(self, name, device="auto", preset="balanced", backend="faster"):
        self.preset = dict(PRESETS.get(preset, PRESETS["balanced"]))
        if name != 'turbo':
            raise ValueError('Bản portable kèm model turbo. Chọn turbo để chạy không cần tải model.')
        try:
            self._load_faster(name, device)
        except Exception as error:
            if device == 'cpu':
                raise
            self.log('GPU không khả dụng (%s); chuyển nhận dạng sang CPU.' % error)
            self.preset['batch'] = min(4, self.preset['batch'])
            self._load_faster(name, 'cpu')

    def _load_faster(self, name, device):
        try:   # nạp sẵn DLL CUDA (cublas/cudnn) đi kèm torch để ctranslate2 dùng chung
            import torch
            lib = os.path.join(os.path.dirname(torch.__file__), "lib")
            if hasattr(os, "add_dll_directory") and os.path.isdir(lib):
                if not self._dll_handles:
                    self._dll_handles.append(os.add_dll_directory(lib))
        except Exception:
            pass
        import ctranslate2
        from faster_whisper import WhisperModel
        ngpu = ctranslate2.get_cuda_device_count()
        if device == "auto":
            device = "cuda" if ngpu > 0 else "cpu"
        elif device == "cuda" and ngpu == 0:
            raise RuntimeError("không thấy GPU CUDA")
        if device == 'cpu': self.preset['batch'] = min(4,self.preset['batch'])
        compute = self.preset["compute"] if device == "cuda" else "int8"
        key = ("faster", name, device, compute)
        if self.model_key == key:
            return
        self.unload()
        self.log("Đang nạp model '%s' (faster-whisper, %s, %s)... model đã kèm trong portable." % (name, device.upper(), compute))
        t0 = time.perf_counter()
        self.fw = WhisperModel(name, device=device, compute_type=compute, cpu_threads=4)
        self.model_key, self.device, self.backend = key, device, "faster"
        self.log("Đã nạp model (%s)." % fmt_dur(time.perf_counter() - t0))

    def _load_openai(self, name, device):
        import torch
        import whisper
        has_cuda = torch.cuda.is_available()
        if device == "auto":
            device = "cuda" if has_cuda else "cpu"
        elif device == "cuda" and not has_cuda:
            raise RuntimeError("Chọn CUDA nhưng PyTorch không thấy GPU. Chạy install.bat lại hoặc chọn 'auto/cpu'.")
        key = ("openai", name, device)
        if self.model_key == key:
            return
        if name not in whisper.available_models():
            raise RuntimeError("Model '%s' không có trong bản openai-whisper đang cài. Chạy: pip install -U openai-whisper" % name)
        self.unload()
        self.log("Đang nạp model '%s' (openai-whisper, %s)... model đã kèm trong portable." % (name, device.upper()))
        t0 = time.perf_counter()
        self.model = whisper.load_model(name, device=device)
        self.model_key, self.device, self.backend = key, device, "openai"
        self.log("Đã nạp model (%s)." % fmt_dur(time.perf_counter() - t0))

    # -- nhận dạng: trả về (result_dict, độ dài audio giây) --------------------
    def transcribe(self, path, language, prompt, on_progress):
        if self.cancel.is_set():
            raise Cancelled()
        if self.backend == "faster":
            while True:
                try:
                    return self._transcribe_faster(path, language, prompt, on_progress)
                except RuntimeError as exc:
                    message=str(exc).lower()
                    if 'out of memory' in message and self.preset['batch'] > 1:
                        self.preset['batch'] = max(1,self.preset['batch']//2)
                        self.fw_batched = None
                        self.log('Thiếu VRAM, thử lại với batch=%d' % self.preset['batch'])
                        continue
                    if self.device == 'cuda' and any(word in message for word in ('cuda','cudnn','cublas','driver','out of memory','dll')):
                        name=self.model_key[1]
                        self.log('GPU không xử lý được; tiếp tục nhận dạng bằng CPU.')
                        self.preset['batch']=min(4,self.preset['batch'])
                        self._load_faster(name,'cpu')
                        continue
                    raise
        return self._transcribe_openai(path, language, prompt, on_progress)

    def _transcribe_faster(self, path, language, prompt, on_progress):
        p = self.preset
        kw = dict(language=None if language in (None, "auto") else language, task="transcribe",
                  beam_size=p["beam"], word_timestamps=True, initial_prompt=prompt or None,
                  vad_filter=True, vad_parameters=dict(min_silence_duration_ms=500))   # bỏ qua đoạn im lặng
        if p["batch"] > 1:
            if self.fw_batched is None:
                from faster_whisper import BatchedInferencePipeline
                self.fw_batched = BatchedInferencePipeline(self.fw)
            self.fw_batched.last_speech_timestamp = 0.0
            if language == 'zh':
                # Silero can reject quiet Chinese dialogue under film music.
                # Process every 30-second window instead of deleting those spans.
                import numpy as np
                from faster_whisper.audio import decode_audio
                audio = path if isinstance(path,np.ndarray) else decode_audio(path)
                duration = len(audio)/16000
                count=max(1,math.ceil(duration/30))
                # Equal windows avoid a last 20-ms chunk hallucinating a whole
                # sentence. Every source sample still belongs to one window.
                step=duration/count
                clips = [dict(start=i*step,end=min((i+1)*step,duration))
                         for i in range(count)]
                kw['vad_filter'] = False
                segs, info = self.fw_batched.transcribe(audio, batch_size=p["batch"], clip_timestamps=clips, **kw)
            else:
                segs, info = self.fw_batched.transcribe(path, batch_size=p["batch"], **kw)
        else:
            if language == 'zh': kw['vad_filter'] = False
            segs, info = self.fw.transcribe(path, condition_on_previous_text=False,
                                            hallucination_silence_threshold=2.0, **kw)
        dur = float(info.duration or 0) or 1.0
        out = []
        for seg in segs:
            if self.cancel.is_set():
                raise Cancelled()
            out.append({"start": seg.start, "end": seg.end, "text": seg.text,
                        "words": [{"word": w.word, "start": w.start, "end": w.end} for w in (seg.words or [])]})
            on_progress(min(seg.end * 100.0 / dur, 100.0))
        return {"language": info.language, "segments": out}, dur

    def _transcribe_openai(self, path, language, prompt, on_progress):
        if not ensure_ffmpeg():
            raise RuntimeError("openai-whisper cần ffmpeg. Cài ffmpeg hoặc chọn faster-whisper.")
        import tqdm as tqdm_mod
        import whisper
        eng = self
        audio = whisper.load_audio(path)
        dur = len(audio) / 16000.0

        class _Prog:                       # thay tqdm trong whisper để lấy % và cho phép dừng
            def __init__(self, *a, total=None, **k):
                self.total, self.n = (total or 1), 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def update(self, n=1):
                self.n += n
                if eng.cancel.is_set():
                    raise Cancelled()
                on_progress(min(self.n * 100.0 / self.total, 100.0))

            def close(self):
                pass

        original = tqdm_mod.tqdm
        tqdm_mod.tqdm = _Prog
        try:
            beam = self.preset["beam"]
            result = self.model.transcribe(
                audio,
                language=None if language in (None, "auto") else language,
                task="transcribe",
                word_timestamps=True,
                condition_on_previous_text=False,
                hallucination_silence_threshold=2.0,
                initial_prompt=prompt or None,
                beam_size=beam if beam > 1 else None,
                fp16=(self.device == "cuda"),
                verbose=False,
            )
        finally:
            tqdm_mod.tqdm = original
        return result, dur

    # -- 1 file --------------------------------------------------------------
    def process(self, path, cfg, on_progress):
        """cfg: src, dst, prompt, max_chars, max_lines, max_dur, formats(set), outdir, skip_existing.
        Trả về dict: files, audio, t_asr, t_tr, total, cues (files rỗng nếu bỏ qua)."""
        cfg = dict(cfg, voice=False)
        t0 = time.perf_counter()
        info = dict(files=[], audio=0.0, t_asr=0.0, t_tr=0.0, total=0.0, cues=0)
        base = os.path.splitext(os.path.basename(path))[0]
        outdir = cfg.get("outdir") or os.path.dirname(path)
        if cfg.get("voice"):
            outdir = os.path.join(outdir, base)
        os.makedirs(outdir, exist_ok=True)
        base_path = os.path.join(outdir, base)
        src_requested = cfg.get("src", "auto")
        formats = {"srt"} if cfg.get("voice") else cfg["formats"]
        candidates = ([src_requested] if src_requested != "auto" else
                      [code for code, _ in LANGUAGES])
        complete = any(all(os.path.isfile("%s.%s.%s" % (base_path, lang, fmt))
                           for lang in {source, cfg.get("dst") or source}
                           for fmt in formats) for source in candidates)
        if cfg.get("skip_existing") and not cfg.get("voice") and complete:
            self.log("Bỏ qua (đã có sub): " + os.path.basename(path))
            return info

        dst = cfg.get("dst")
        share = (0.40 if dst else 0.55) if cfg.get("voice") else (0.85 if dst else 0.97)
        tr_end = 55 if cfg.get("voice") else 97
        from checkpoints import Cache, fingerprint, job_cache
        # Cache follows the input, independent of the selected output folder.
        cache = job_cache(os.path.abspath(path))
        review_items = []
        (cache.root/'source_review.txt').write_text('',encoding='utf-8')
        def review_log(message):
            self.log(message)
            if message.startswith("Cần kiểm tra"):
                review_items.append(message)
                with open(cache.root / "source_review.txt", "a", encoding="utf-8") as f:
                    f.write(message + "\n")
        asr_key = ["asr-v61", fingerprint(path), cfg.get("model"), cfg.get("src"), cfg.get("prompt"), cfg.get("preset"), cfg.get("backend")]
        cached = cache.get(asr_key)
        if cached:
            import torch
            self.device = "cuda" if cfg.get("device", "auto") != "cpu" and torch.cuda.is_available() else "cpu"
            result, audio_sec = cached
            self.log("Dùng kết quả nhận dạng đã lưu.")
        else:
            if self.fw is None and self.model is None and cfg.get("model"):
                self.load_model(cfg.get("model", "turbo"), cfg.get("device", "auto"), cfg.get("preset", "balanced"), cfg.get("backend", "faster"))
            result, audio_sec = self.transcribe(path, cfg.get("src", "auto"), cfg.get("prompt"), lambda p: on_progress(p * share))
            cache.put(asr_key, [result, audio_sec])
        # Keep ASR available until suspect intervals have been retried.
        info["t_asr"] = time.perf_counter() - t0
        info["audio"] = audio_sec
        if self.cancel.is_set():
            raise Cancelled()

        from timeline_audio import media_timing
        try:
            media_sec, audio_offset = media_timing(path)
        except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            if cfg.get("voice"):
                raise
            media_sec, audio_offset = audio_sec, 0.0
            self.log("Không đọc được timeline container; dùng timeline audio: %s" % exc)
        info["audio"] = media_sec
        src = result.get("language") or (cfg.get("src") if cfg.get("src") != "auto" else "en")
        cjk = src in CJK
        width = 20 if cjk else int(cfg["max_chars"])
        words = collect_words(result)
        if audio_offset:
            words = [dict(w, start=w["start"]+audio_offset, end=w["end"]+audio_offset) for w in words]
        if not words:
            raise RuntimeError("Không phát hiện giọng nói trong file")
        total = width * int(cfg["max_lines"])
        cues = build_cues(words, total, float(cfg["max_dur"]), cjk=cjk)
        from timeline_audio import normalize_cues
        cues = normalize_cues(cues, media_sec, min_duration=0.25 if cfg.get("voice") else 0.001, log=review_log)
        cues = polish_timing(merge_orphans(cues, total, float(cfg["max_dur"]), cjk=cjk))
        cues = normalize_cues(cues, media_sec, min_duration=0.001, log=review_log)
        cues = fit_cues(cues, width, int(cfg["max_lines"]), float(cfg["max_dur"]))
        from speech_quality import repair_cues
        cues = repair_cues(cues, path, src, self, cfg, cache, fingerprint(path), review_log)
        self.unload()
        cues = fit_cues(cues, width, int(cfg["max_lines"]), float(cfg["max_dur"]))
        cues = normalize_cues(cues, media_sec, min_duration=0.001, log=review_log)
        outs = [] if cfg.get("voice") else write_outputs("%s.%s" % (base_path, src), cues, formats, width, cjk)
        info["cues"] = len(cues)

        tcues = cues
        if dst and dst != src:
            if self.cancel.is_set():
                raise Cancelled()
            on_progress(share * 100)
            t1 = time.perf_counter()
            tr_progress = lambda f: on_progress(share * 100 + f * (tr_end - share * 100))
            texts = None
            if not cfg.get("offline_translation", False):
                try:
                    texts, fails = translate_texts([c["text"] for c in cues], src, dst, progress=tr_progress,
                                                   cancel=self.cancel,cache=cache,log=review_log)
                except RuntimeError as exc:
                    self.log('Dịch mạng không khả dụng (%s); chuyển sang M2M100 cục bộ.'%exc)
            if texts is None:
                if self.local_translator is None:
                    self.log("Đang nạp model dịch cục bộ đã kèm trong portable...")
                    from local_translation import LocalTranslator
                    self.local_translator = LocalTranslator(self.device)
                texts, fails = self.local_translator.translate([c["text"] for c in cues], src, dst, tr_progress, self.cancel, cache=cache, log=review_log)
            if self.cancel.is_set():
                raise Cancelled()
            info["t_tr"] = time.perf_counter() - t1
            if fails:
                self.log("Cảnh báo: %d cue dịch lỗi (mạng?), giữ nguyên bản gốc ở các cue đó" % fails)
            tcues = [dict(c, text=t) for c, t in zip(cues, texts)]
            if not cfg.get("voice"):
                tcues = fit_cues(tcues, 20 if dst in CJK else int(cfg["max_chars"]), int(cfg["max_lines"]), float(cfg["max_dur"]))
            dcjk = dst in CJK
            if not cfg.get("voice"):
                outs += write_outputs("%s.%s" % (base_path, dst), tcues, formats,
                                      20 if dcjk else int(cfg["max_chars"]), dcjk)
        self.unload()
        if cfg.get("voice"):
            if dst != "vi":
                raise ValueError("Tạo giọng chỉ hỗ trợ đầu ra tiếng Việt")
            from voice_engine import synthesize
            if self.voice_engine is None:
                from vieneu import Vieneu
                import torch
                if self.device == "cuda" and torch.cuda.is_available():
                    self.log("Đang nạp VieNeu-TTS GPU/CUDA, batch tối đa 16...")
                    try:
                        self.voice_engine = Vieneu(backend="pytorch", device="cuda", max_batch_size=16)
                    except Exception as exc:
                        self.log("Không nạp được TTS GPU (%s), dùng CPU/ONNX." % exc)
                        torch.cuda.empty_cache()
                        self.voice_engine = Vieneu(backend="onnx")
                else:
                    self.log("Đang nạp VieNeu-TTS CPU/ONNX...")
                    self.voice_engine = Vieneu(backend="onnx")
            self.log("Đang tạo giọng tiếng Việt theo mẫu...")
            outs += synthesize(self.voice_engine, tcues, cfg["reference"], base_path + ".vi.voice",
                               formats, int(cfg["max_chars"]), self.cancel,
                               lambda f: on_progress(55 + f * 44), log=review_log,
                               second_reference=cfg.get("reference2") if cfg.get("two_voices") else None,
                               switch_time=media_sec / 2 if cfg.get("two_voices") else None, total_duration=media_sec, cache=cache)
        info["review_count"] = len(review_items)
        info["files"] = outs
        info["total"] = time.perf_counter() - t0
        on_progress(100)
        self.log("%s [%s] %d cue | audio %s | nhận dạng %s (x%.1f) | dịch %s | tổng %s" % (
            os.path.basename(path), src, info["cues"], fmt_dur(audio_sec), fmt_dur(info["t_asr"]),
            audio_sec / max(info["t_asr"], 0.001), fmt_dur(info["t_tr"]), fmt_dur(info["total"])))
        return info
