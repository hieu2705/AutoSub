"""Detect corrupt ASR output, retry the source interval, and mark unresolved speech."""
import re
import subprocess
import numpy as np
from subtitle_engine import Cancelled, ensure_ffmpeg

UNCLEAR='[Không nhận dạng rõ]'
UNTRANSLATED='[Chưa dịch được]'
MARKERS={UNCLEAR,UNTRANSLATED}

def is_marker(text): return ' '.join(text.split()) in MARKERS

def is_suspect(text):
    if '\ufffd' in text: return True
    compact=''.join(c for c in text.casefold() if c.isalnum())
    if re.search(r'(.)\1{15,}',compact): return True
    if len(compact)<24: return False
    # Translation can loop on one word after an otherwise valid sentence.
    if re.search(r'\b(\w+)(?:\s+\1){7,}\b',text.casefold()): return True
    if re.search(r'\b((?:\w+\s+){0,3}\w+)(?:[\s,!.?]+\1){5,}\b',text.casefold()): return True
    if re.search(r'\b((?:\w+[\s,!?]+){1,11}\w+)(?:[\s,.!?]+\1){4,}\b',text.casefold()): return True
    return bool(re.search(r'(.{2,10}?)\1{7,}',compact))

def extract_audio(path,start,duration,cancel):
    if not ensure_ffmpeg(): raise RuntimeError('Cần ffmpeg để nhận dạng lại đoạn lỗi')
    proc=subprocess.Popen(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-ss',str(start),'-i',str(path),'-t',str(duration),'-vn','-ac','1','-ar','16000','-f','f32le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        while True:
            if cancel.is_set(): raise Cancelled()
            try:
                audio,error=proc.communicate(timeout=.2);break
            except subprocess.TimeoutExpired: pass
        if proc.returncode: raise RuntimeError(error.decode('utf-8',errors='replace')[-500:])
        return np.frombuffer(audio,dtype=np.float32).copy()
    finally:
        if proc.poll() is None: proc.kill();proc.communicate()

def repair_cues(cues,path,src,engine,cfg,cache,source_signature,log):
    output=[]
    for index,cue in enumerate(cues):
        if engine.cancel.is_set(): raise Cancelled()
        if not is_suspect(cue['text']):
            output.append(cue);continue
        key=['repair-asr-v51',source_signature,cue['start'],cue['end'],cue['text'],cfg.get('model'),src]
        repaired=cache.get(key)
        if repaired is None:
            log('Nhận dạng lại câu %d (%.2f–%.2fs): chuỗi ký tự bất thường'%(index+1,cue['start'],cue['end']))
            try:
                if engine.fw is None:
                    engine.load_model(cfg.get('model','turbo'),cfg.get('device','auto'),'accurate','faster')
                old=engine.preset
                engine.preset=dict(old,batch=1,beam=5)
                try:
                    # No full-video decode and no inherited prompt on the retry.
                    audio=extract_audio(path,max(0,cue['start']),min(30,max(.2,cue['end']-cue['start'])),engine.cancel)
                    result,_=engine._transcribe_faster(audio,src,'',lambda p:None)
                    repaired=' '.join(s['text'].strip() for s in result.get('segments',[])).strip()
                finally: engine.preset=old
                if not repaired or is_suspect(repaired): repaired=UNCLEAR
            except Cancelled: raise
            except Exception as exc:
                log('Cần kiểm tra nhận dạng câu %d: %s'%(index+1,exc))
                repaired=UNCLEAR
            if repaired!=UNCLEAR: cache.put(key,repaired)
        log('Cần kiểm tra nhận dạng câu %d (%.2f–%.2fs): %s → %s'%(index+1,cue['start'],cue['end'],cue['text'],repaired))
        output.append(dict(cue,text=repaired))
    return output
