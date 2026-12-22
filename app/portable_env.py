"""Resolve every portable resource relative to this app, before third-party imports."""
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
_dll_handles=[]
_site_loaded=False


def configure():
    global _site_loaded
    data=ROOT/'data'
    for name in ('profile/Desktop','tmp','torch','numba','torchinductor','triton'):
        (data/name).mkdir(parents=True,exist_ok=True)
    os.environ.update(
        AUTOSUB_PORTABLE_ROOT=str(ROOT),
        AUTOSUB_TRANSLATION_MODEL=str(ROOT/'models'/'translation'),
        HF_HOME=str(ROOT/'models'),HF_HUB_CACHE=str(ROOT/'models'/'hub'),
        HUGGINGFACE_HUB_CACHE=str(ROOT/'models'/'hub'),
        HF_MODULES_CACHE=str(ROOT/'models'/'modules'),
        HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
        HF_HUB_DISABLE_SYMLINKS_WARNING='1',
        USERPROFILE=str(data/'profile'),TMP=str(data/'tmp'),TEMP=str(data/'tmp'),
        TORCH_HOME=str(data/'torch'),NUMBA_CACHE_DIR=str(data/'numba'),
        TORCHINDUCTOR_CACHE_DIR=str(data/'torchinductor'),TRITON_CACHE_DIR=str(data/'triton'),
        PYTHONUTF8='1',PYTHONIOENCODING='utf-8',PYTHONNOUSERSITE='1',
        TOKENIZERS_PARALLELISM='false',OMP_NUM_THREADS='4',MKL_NUM_THREADS='4')
    packages=ROOT/'runtime'/'Lib'/'site-packages'
    # Load only this distribution's .pth files. Never enable the Windows
    # per-user site, registry paths, or a system Python installation.
    if not _site_loaded:
        import site
        site.ENABLE_USER_SITE=False
        site.addsitedir(str(packages))
        _site_loaded=True
    directories=[ROOT/'runtime',ROOT/'runtime'/'DLLs',ROOT/'ffmpeg'/'bin',
                 packages/'torch'/'lib',packages/'wx',packages/'onnxruntime'/'capi',packages/'ctranslate2']
    os.environ['PATH']=os.pathsep.join(map(str,directories))+os.pathsep+os.environ.get('PATH','')
    if hasattr(os,'add_dll_directory') and not _dll_handles:
        for directory in directories:
            if directory.is_dir():
                _dll_handles.append(os.add_dll_directory(str(directory)))


configure()
