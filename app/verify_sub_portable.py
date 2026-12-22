import portable_env
import json,threading,unittest
from pathlib import Path
from portable_boot import check
from job_runner import run_isolated
from local_translation import LocalTranslator

def main():
    print(json.dumps(check(),ensure_ascii=False),flush=True)
    print('Running CPU recognition in worker...',flush=True)
    root=portable_env.ROOT
    out=root/'data'/'qa';out.mkdir(parents=True,exist_ok=True)
    cfg=dict(src='en',dst=None,formats={'srt','vtt'},model='turbo',preset='balanced',backend='faster',device='cpu',max_chars=42,max_lines=2,max_dur=7,prompt='',outdir=str(out),voice=False)
    info=run_isolated(str(root/'app'/'sample.wav'),cfg,threading.Event(),lambda p:None,print)
    text=Path(next(p for p in info['files'] if p.endswith('.srt'))).read_text(encoding='utf-8')
    assert 'Hello everyone' in text and 'subtitles' in text,text
    assert all(Path(p).suffix in ('.srt','.vtt') for p in info['files'])
    print('Loading CPU translation...',flush=True)
    translator=LocalTranslator('cpu')
    texts,failed=translator.translate(['I have two books.'],'en','vi',lambda p:None,threading.Event())
    assert texts and not texts[0].startswith('['),texts
    print('CPU_OFFLINE_TRANSLATION '+str(texts),flush=True)
    print('PORTABLE_SUB_PASS',flush=True)

if __name__=='__main__':main()
