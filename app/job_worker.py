import portable_env
"""One isolated process per input file. The UI can stop it at any time."""
import os,sys,json,threading,time,logging
os.environ.setdefault('OMP_NUM_THREADS','4')
os.environ.setdefault('MKL_NUM_THREADS','4')
os.environ.setdefault('TOKENIZERS_PARALLELISM','false')

def emit(kind,value):
    print('@@AUTOSUB '+json.dumps(dict(kind=kind,value=value),ensure_ascii=False),flush=True)

def main():
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),0x20)
    logging.basicConfig(filename=os.path.join(os.path.dirname(__file__),'worker.log'),level=logging.WARNING,encoding='utf-8')
    from subtitle_engine import Engine,Cancelled
    data=json.loads(sys.stdin.readline()); cfg=data['cfg']; cfg['formats']=set(cfg['formats'])
    eng=Engine(lambda m:emit('log',m))
    def poll():
        while not eng.cancel.wait(.15):
            if os.path.exists(data['cancel_file']): eng.cancel.set()
    threading.Thread(target=poll,daemon=True).start()
    try:
        import torch
        torch.set_num_threads(4)
        torch.set_num_interop_threads(2)
        if torch.cuda.is_available():
            torch.cuda.set_per_process_memory_fraction(0.80)
        info=eng.process(data['path'],cfg,lambda p:emit('progress',p))
        emit('result',info)
    except Cancelled: emit('cancelled',True)
    except Exception as exc:
        logging.exception('Job failed')
        emit('error',str(exc))
    finally: eng.unload()

if __name__=='__main__': main()
