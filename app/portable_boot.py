"""Launch with the bundled interpreter; never invokes a system Python or pip."""
import argparse
import json
from pathlib import Path
import runpy
import sys
import traceback
from portable_env import ROOT,configure


def check():
    import site
    import torch,wx,pydantic_core,ctranslate2,av
    import transformers,scipy,soundfile
    from huggingface_hub import snapshot_download
    repos=['mobiuslabsgmbh/faster-whisper-large-v3-turbo']
    models={repo:snapshot_download(repo,local_files_only=True) for repo in repos}
    translation=ROOT/'models'/'translation'
    assert (translation/'pytorch_model.bin').is_file()
    if (ROOT/'runtime'/'python312._pth').is_file():
        assert all(Path(p).resolve().is_relative_to(ROOT) for p in sys.path if p),sys.path
    else:
        assert Path(sys.prefix).resolve() == ROOT/'runtime'
    assert Path(sys.executable).resolve().is_relative_to(ROOT)
    assert not site.ENABLE_USER_SITE
    import shutil
    assert shutil.which('ffmpeg') and shutil.which('ffprobe')
    return dict(python=sys.version,executable=sys.executable,prefix=sys.prefix,
                isolated=sys.flags.isolated,user_site=site.ENABLE_USER_SITE,
                torch=torch.__version__,cuda=torch.cuda.is_available(),sys_path=sys.path,
                ffmpeg=shutil.which('ffmpeg'),ffprobe=shutil.which('ffprobe'),models=models,
                translation=str(translation))


def main():
    configure()
    parser=argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--report')
    args=parser.parse_args()
    try:
        if args.check:
            result=check()
            if args.report:
                Path(args.report).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
        else:
            runpy.run_path(str(Path(__file__).with_name('whisper_autosub.py')),run_name='__main__')
    except Exception:
        log=ROOT/'data'/'portable_error.log'
        log.parent.mkdir(exist_ok=True,parents=True)
        log.write_text(traceback.format_exc(),encoding='utf-8')
        if sys.stderr is not None:
            print(log.read_text(encoding='utf-8'),file=sys.stderr,flush=True)
        else:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,'Không mở được AutoSub. Xem lỗi tại:\n'+str(log),'AutoSub Portable',0x10)
        return 1
    return 0


if __name__=='__main__': raise SystemExit(main())
