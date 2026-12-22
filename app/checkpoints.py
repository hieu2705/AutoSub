import hashlib
import json
from pathlib import Path
from subtitle_engine import atomic_text

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()

def fingerprint(path):
    p=Path(path).resolve(); st=p.stat()
    return [str(p),st.st_size,st.st_mtime_ns]

class Cache:
    def __init__(self,root):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True)
    def get(self,key):
        try: return json.loads((self.root/(digest(key)+'.json')).read_text(encoding='utf-8'))
        except (OSError,ValueError): return None
    def put(self,key,value):
        with atomic_text(str(self.root/(digest(key)+'.json')),encoding='utf-8') as f:
            json.dump(value,f,ensure_ascii=False)

def spoken_text(text,log=None):
    import re
    text=' '.join(text.split())
    from speech_quality import is_suspect
    if is_suspect(text):
        if log: log('Cần kiểm tra bản dịch lặp bất thường: '+text)
        return '[Chưa dịch được]'
    if re.search(r'[\u3400-\u9fff]',text):
        original=text
        text='[Chưa dịch được]'
        if log: log('Cần kiểm tra đoạn còn tiếng Trung: %s; giữ dấu trong sub và khoảng lặng trong audio.'%original)
    return text


def job_cache(base):
    # Keep the result directory limited to deliverables.
    root=Path(__file__).parent/'work_cache'/digest(str(Path(base).resolve()))
    return Cache(root)
