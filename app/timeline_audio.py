"""Place speech on the source timeline; never accumulate narration durations."""
import json,math,os,shutil,subprocess
from pathlib import Path
import numpy as np
from subtitle_engine import Cancelled,ensure_ffmpeg

def normalize_cues(cues, duration, min_duration=0.25, log=None):
    """Repair simultaneous/overlapping Whisper timestamps without dropping text.

    Very short adjacent fragments become one utterance. A final fragment may
    borrow silence, but never runs beyond the media duration.
    """
    output = []
    changed = 0
    for raw in sorted(cues, key=lambda c: float(c['start'])):
        start, end = float(raw['start']), float(raw['end'])
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError('Timestamp phụ đề không hợp lệ')
        start = max(0.0, min(start, duration))
        end = max(start, min(end, duration))
        cue = dict(raw, start=start, end=end)
        if output and (start < output[-1]['end'] - 0.00001
                       or start == output[-1]['start']
                       or (output[-1]['end'] - output[-1]['start'] < min_duration
                           and start - output[-1]['end'] < 0.3)):
            previous = output[-1]
            previous['end'] = max(previous['end'], end)
            previous['text'] += ' ' + cue['text']
            changed += 1
        elif end > start and start < duration:
            output.append(cue)
        elif output:
            output[-1]['text'] += ' ' + cue['text']
            changed += 1
        else:
            raise ValueError('Không có khoảng thoại hợp lệ trong video')
    # Extend into available silence. Merge a final tiny fragment backwards when
    # no silence is available (e.g. zero-length words at the very end).
    for i, cue in enumerate(output):
        limit = output[i+1]['start'] if i+1 < len(output) else duration
        cue['end'] = min(limit, max(cue['end'], cue['start'] + min_duration))
    if len(output) > 1 and output[-1]['end'] - output[-1]['start'] < min_duration:
        last = output.pop()
        output[-1]['text'] += ' ' + last['text']
        output[-1]['end'] = last['end']
        changed += 1
    if changed and log:
        log('Đã gộp/sửa %d mốc thoại trùng hoặc quá ngắn; giữ toàn bộ nội dung.' % changed)
    return output


def split_at_switch(cues, switch_time):
    """Split the crossing sentence at a word boundary, exactly at 50% time."""
    output = []
    for cue in cues:
        if cue['start'] < switch_time < cue['end']:
            from speech_quality import is_marker
            if is_marker(cue['text']):
                output.extend([dict(cue, end=switch_time),dict(cue, start=switch_time)])
                continue
            if min(switch_time-cue['start'],cue['end']-switch_time)<0.25:
                # Do not squeeze a whole word into a few milliseconds just to
                # create a fragment on the other side of the exact boundary.
                if switch_time-cue['start'] >= cue['end']-switch_time:
                    output.append(dict(cue,end=switch_time))
                else:
                    output.append(dict(cue,start=switch_time))
                continue
            words = cue['text'].split()
            if len(words) > 1:
                fraction = (switch_time-cue['start'])/(cue['end']-cue['start'])
                cut = max(1, min(len(words)-1, round(len(words)*fraction)))
                output.extend([dict(cue, end=switch_time, text=' '.join(words[:cut])),
                               dict(cue, start=switch_time, text=' '.join(words[cut:]))])
            else:
                # A single word belongs to the half containing most of its slot.
                if switch_time-cue['start'] >= cue['end']-switch_time:
                    output.append(dict(cue, end=switch_time))
                else:
                    output.append(dict(cue, start=switch_time))
        else:
            output.append(dict(cue))
    return output


def merge_speech_fragments(cues, switch_time=None):
    """Join crowded sub-second fragments to nearby speech in the same half."""
    from speech_quality import is_marker
    output=[]
    for raw in cues:
        cue=dict(raw)
        crowded=cue['end']-cue['start']<1.2 and len(cue['text'].split())>6
        if output:
            previous=output[-1]
            same_half=switch_time is None or (previous['start']<switch_time)==(cue['start']<switch_time)
            previous_crowded=previous['end']-previous['start']<1.2 and len(previous['text'].split())>6
            if (same_half and (crowded or previous_crowded) and cue['start']-previous['end']<.4
                    and cue['end']-previous['start']<=12
                    and not is_marker(cue['text']) and not is_marker(previous['text'])):
                previous['end']=cue['end']
                previous['text']+=' '+cue['text']
                continue
        output.append(cue)
    return output

def media_timing(path):
    ensure_ffmpeg()
    ffprobe=shutil.which('ffprobe')
    if not ffprobe: raise RuntimeError('Cần ffprobe đi kèm FFmpeg để đo thời lượng video')
    result=subprocess.run([ffprobe,'-v','error','-show_entries','format=duration,start_time:stream=codec_type,start_time','-of','json',str(path)],capture_output=True,timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode: raise RuntimeError('Không đọc được thời lượng video: '+result.stderr.decode('utf-8',errors='replace'))
    data=json.loads(result.stdout)
    duration=float(data['format']['duration'])
    origin=float(data['format'].get('start_time',0))
    audio=next((s for s in data.get('streams',[]) if s['codec_type']=='audio'),{})
    offset=max(0,float(audio.get('start_time',origin))-origin)
    if not math.isfinite(duration) or duration<=0: raise ValueError('Thời lượng media không hợp lệ')
    return duration,offset

def fit_audio(audio,rate,capacity,cancel):
    if cancel.is_set(): raise Cancelled()
    capacity = int(capacity)
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if capacity <= 0: raise ValueError('Khoảng thoại phải lớn hơn 0')
    if not len(audio) or not np.isfinite(audio).all():
        raise ValueError('Audio đầu vào không hợp lệ')
    if len(audio)<=capacity: return audio,1.0
    ratio=len(audio)/capacity
    factors=[];remaining=ratio
    while remaining>2: factors.append('atempo=2');remaining/=2
    factors.append('atempo=%.10f'%remaining)
    proc=subprocess.Popen(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-f','f32le','-ar',str(rate),'-ac','1','-i','pipe:0','-af',','.join(factors),'-f','f32le','pipe:1'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    payload=np.asarray(audio,dtype='<f4').tobytes()
    try:
        while True:
            if cancel.is_set(): raise Cancelled()
            try:
                raw,error=proc.communicate(input=payload,timeout=.2);break
            except subprocess.TimeoutExpired: payload=None
        if proc.returncode: raise RuntimeError('Lỗi căn tốc độ giọng: '+error.decode('utf-8',errors='replace')[-500:])
        fitted=np.frombuffer(raw,dtype='<f4').copy()
        if not len(fitted):
            # atempo emits no frames for extremely short target slots. Recover
            # the complete waveform instead of aborting an hour-long video.
            from scipy.signal import resample
            fitted=resample(audio,capacity).astype(np.float32)
        if not np.isfinite(fitted).all(): raise RuntimeError('Audio sau căn tốc độ không hợp lệ')
        # atempo is frame-based. Correct any small duration excess by resampling
        # the complete waveform, rather than cutting off the end of a word.
        if len(fitted)>capacity:
            from scipy.signal import resample
            fitted=resample(fitted,capacity).astype(np.float32)
        return fitted,ratio
    finally:
        if proc.poll() is None: proc.kill();proc.communicate()

class TimelineWriter:
    def __init__(self,out,rate,duration,cancel,log=None):
        self.out,self.rate,self.cancel,self.log=out,rate,cancel,log
        self.total=round(duration*rate);self.cursor=0;self.records=[]
        self.zero=np.zeros(rate,dtype=np.float32)
    def silence_to(self,target):
        while self.cursor<target:
            if self.cancel.is_set(): raise Cancelled()
            n=min(self.rate,target-self.cursor)
            self.out.write(self.zero[:n]);self.cursor+=n
    def add(self,cue,audio,next_start=None,voice=None,boundary=None):
        start=max(0,round(cue['start']*self.rate))
        end=min(self.total,round(cue['end']*self.rate))
        limit = self.total
        if next_start is not None: limit=min(limit,round(next_start*self.rate))
        if boundary is not None: limit=min(limit,round(boundary*self.rate))
        end=min(end,limit)
        # Borrow up to one second of following silence for a more natural pace.
        if len(audio)>end-start:
            end=min(limit, max(end, min(start+len(audio), end+self.rate)))
        if start<self.cursor or end<=start:
            raise ValueError('Mốc phụ đề chồng nhau hoặc ngoài video tại %.3fs'%cue['start'])
        self.silence_to(start)
        fitted,ratio=fit_audio(audio,self.rate,end-start,self.cancel)
        if ratio>1.8 and self.log:
            self.log('Cần kiểm tra tốc độ đọc %.2fx tại %.2fs; bản dịch dài hơn khoảng thoại nguồn.'%(ratio,cue['start']))
        self.out.write(fitted);self.cursor+=len(fitted)
        speech_end=self.cursor
        self.silence_to(end)
        self.records.append(dict(start=start/self.rate,end=end/self.rate,speech_end=speech_end/self.rate,tempo=ratio,voice=voice,text=cue['text']))
        # Subtitle timing follows the rendered voice, not the source slot's
        # trailing silence. Keep slot padding for video sync and the next cue.
        return dict(start=start/self.rate,end=speech_end/self.rate,text=cue['text'])
    def finish(self):
        self.silence_to(self.total)
