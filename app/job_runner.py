import json,os,sys,queue,subprocess,tempfile,threading,time
from pathlib import Path
from subtitle_engine import Cancelled

def run_isolated(path,cfg,cancel,progress,log):
    with tempfile.TemporaryDirectory(prefix='autosub-job-') as directory:
        cancel_file=str(Path(directory)/'cancel')
        python=str(Path(sys.executable).with_name('python.exe')) if sys.platform=='win32' else sys.executable
        proc=subprocess.Popen([python,'-X','utf8','-u',str(Path(__file__).with_name('job_worker.py'))],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        messages=queue.Queue(); tail=[]; result=None; stopped_at=None
        def reader():
            for line in proc.stdout: messages.put(line)
            messages.put(None)
        reader_thread=threading.Thread(target=reader,daemon=True); reader_thread.start()
        try:
            payload=dict(path=path,cfg=dict(cfg,formats=sorted(cfg['formats'])),cancel_file=cancel_file)
            proc.stdin.write(json.dumps(payload,ensure_ascii=False)+'\n');proc.stdin.close()
            while True:
                if cancel.is_set():
                    if stopped_at is None:
                        Path(cancel_file).touch(); stopped_at=time.monotonic()
                    elif time.monotonic()-stopped_at>3:
                        raise Cancelled()
                try: line=messages.get(timeout=.1)
                except queue.Empty: continue
                if line is None: break
                if not line.startswith('@@AUTOSUB '):
                    tail.append(line.strip());tail=tail[-12:];continue
                item=json.loads(line[len('@@AUTOSUB '):]); kind=item['kind']; value=item['value']
                if kind=='log': log(value)
                elif kind=='progress': progress(value)
                elif kind=='result': result=value
                elif kind=='cancelled': raise Cancelled()
                elif kind=='error': raise RuntimeError(value)
            proc.wait()
            if cancel.is_set(): raise Cancelled()
            if result is None: raise RuntimeError('Tiến trình xử lý kết thúc bất thường: '+' | '.join(tail)[-1500:])
            return result
        finally:
            if proc.poll() is None:
                if sys.platform=='win32':
                    subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                else: proc.kill()
                proc.wait()
            reader_thread.join(timeout=2)
            proc.stdout.close()
