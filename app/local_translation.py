"""Local translation with per-cue retries and persistent checkpoints."""
import re
from subtitle_engine import Cancelled
from checkpoints import spoken_text
from speech_quality import is_marker, is_suspect, UNCLEAR, UNTRANSLATED
INTERJECTIONS={'哎呀':'Ôi trời!','哎哟':'Ôi!','嗯':'Ừ.','啊':'À.','哦':'Ồ.','唉':'Ôi.'}

class LocalTranslator:
    def __init__(self,device='cpu'):
        import torch
        from transformers import M2M100Tokenizer,M2M100ForConditionalGeneration
        self.torch,self.device=torch,device
        torch.set_num_threads(4)
        import os
        model_path=os.environ.get('AUTOSUB_TRANSLATION_MODEL','facebook/m2m100_418M')
        self.tokenizer=M2M100Tokenizer.from_pretrained(model_path,local_files_only=True)
        self.model=M2M100ForConditionalGeneration.from_pretrained(model_path,local_files_only=True,use_safetensors=False).to(device).eval()
        if device == 'cuda':
            self.model.half()
        self.batch_size = 16 if device == 'cuda' else 4

    def _generate(self,texts,bos,cancel,beams=3):
        from transformers import StoppingCriteria,StoppingCriteriaList
        class Stop(StoppingCriteria):
            def __call__(self,*args,**kwargs): return cancel.is_set()
        inputs=self.tokenizer(texts,return_tensors='pt',padding=True,truncation=False).to(self.device)
        if inputs['input_ids'].shape[1]>512: raise ValueError('Cue quá dài để dịch cục bộ')
        with self.torch.inference_mode():
            generated=self.model.generate(**inputs,forced_bos_token_id=bos,max_new_tokens=512,num_beams=beams,stopping_criteria=StoppingCriteriaList([Stop()]))
        if cancel.is_set(): raise Cancelled()
        decoded=self.tokenizer.batch_decode(generated,skip_special_tokens=True)
        return [t.strip() if self.tokenizer.eos_token_id in row[2:].tolist() else '' for t,row in zip(decoded,generated)]

    def translate(self,texts,src,dst,progress,cancel,cache=None,log=None):
        from translation_context import dialogue_override
        self.tokenizer.src_lang=src
        bos=self.tokenizer.get_lang_id(dst)
        out=[]
        batch_size=getattr(self,'batch_size',4)
        for i in range(0,len(texts),batch_size):
            if cancel.is_set(): raise Cancelled()
            batch=texts[i:i+batch_size]
            keys=[('translation-v61',src,dst,t) for t in batch]
            values=[cache.get(k) if cache else None for k in keys]
            for j,raw in enumerate(batch):
                corrected=dialogue_override(texts,i+j,src,dst,log)
                if corrected is not None:
                    values[j]=corrected
                    continue
                if is_marker(raw): values[j]=raw
                elif is_suspect(raw):
                    values[j]=UNCLEAR
                    if log: log('Cần kiểm tra câu %d: nhận dạng lặp bất thường; đánh dấu, không đọc chuỗi lỗi.'%(i+j+1))
            missing=[j for j,v in enumerate(values) if not v]
            if missing:
                try: translated=self._generate([batch[j] for j in missing],bos,cancel)
                except self.torch.OutOfMemoryError:
                    self.torch.cuda.empty_cache()
                    translated=[self._generate([batch[j]],bos,cancel,beams=1)[0] for j in missing]
                for j,value in zip(missing,translated):
                    raw=batch[j]
                    if not value or is_suspect(value) or (dst=='vi' and re.search(r'[\u3400-\u9fff]',value)):
                        if src=='zh' and dst=='vi' and raw.strip(' !?.,。！？') in INTERJECTIONS:
                            value=INTERJECTIONS[raw.strip(' !?.,。！？')]
                        else: value=self._generate([raw],bos,cancel,beams=5)[0] or value
                    if (not value or is_suspect(value)) and len(raw.strip())>6:
                        # Greedy decoding and shorter phrases can recover a beam-search loop.
                        value=self._generate([raw],bos,cancel,beams=1)[0]
                        if not value:
                            parts=re.split(r'(?<=[。！？.!?;；])\s*',raw)
                            parts=[p.strip() for p in parts if p.strip()]
                            if len(parts)==1:
                                words=raw.split()
                                if len(words)>1:
                                    cut=max(1,len(words)//2)
                                    parts=[' '.join(words[:cut]),' '.join(words[cut:])]
                                else:
                                    cut=max(1,len(raw)//2)
                                    parts=[raw[:cut],raw[cut:]]
                            pieces=self._generate(parts,bos,cancel,beams=1)
                            if all(p.strip() and not is_suspect(p) for p in pieces):
                                value=' '.join(pieces)
                                if log: log('Cần kiểm tra câu %d: dịch lại theo cụm ngắn.'%(i+j+1))
                    if value and (is_suspect(value) or (dst=='vi' and re.search(r'[\u3400-\u9fff]',value))):
                        value=''
                    if not value:
                        if not any(c.isalnum() for c in raw): value=raw.strip() or '…'
                        else:
                            value=UNTRANSLATED
                            if log: log('Cần kiểm tra câu %d: chưa dịch được %r; giữ dấu trong sub và khoảng lặng trong MP3.'%(i+j+1,raw))
                    if dst=='vi' and not is_marker(value): value=spoken_text(value,log)
                    values[j]=value
                    if cache and not is_marker(value): cache.put(keys[j],value)
            out.extend(values)
            progress(len(out)/max(1,len(texts)))
        return out,0
