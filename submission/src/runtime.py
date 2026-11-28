"""Resource discovery and real, timestamped execution evidence (no network)."""
import datetime
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import sys
import time
from pathlib import Path
from contracts import write_json


def timestamp(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def sha256(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def offline_guard():
    # Enforced in this Python process, not advertised as an OS network namespace.
    def hook(event, args):
        if event in ('socket.connect', 'socket.connect_ex', 'socket.getaddrinfo'):
            raise PermissionError('Offline parsing: network access disabled by Python audit hook')
    sys.addaudithook(hook)


def resources(path):
    tools = {}
    issues = []
    data = {}
    path = Path(path)
    if path.is_file():
        try:
            import yaml
            data = yaml.safe_load(path.read_text(encoding='utf-8-sig')) or {}
        except Exception as exc:
            issues.append({'kind':'resources_unreadable','reason':f'{type(exc).__name__}: {exc}'})
    else:
        issues.append({'kind':'resources_missing','reason':str(path)+' was not supplied; only installed tools are probed'})
    candidates = []
    def walk(obj, key=''):
        if isinstance(obj, dict):
            for k,v in obj.items(): walk(v, key + '/' + str(k))
        elif isinstance(obj, list):
            for v in obj: walk(v,key)
        elif isinstance(obj, str): candidates.append((key,obj))
    walk(data)
    aliases = {'tesseract':('tesseract','ocr'), 'pdftoppm':('pdftoppm','pdf-render'),
               'pdftotext':('pdftotext','pdf-text'), 'pdfinfo':('pdfinfo',)}
    for name,tags in aliases.items():
        for key,value in candidates:
            possible=Path(value)
            if not possible.is_absolute(): possible=path.parent/possible
            if possible.is_file() and (name in possible.name.lower() or any(t in key.lower() for t in tags)):
                tools[name]=str(possible.resolve()); break
        if name not in tools:
            found=shutil.which(name)
            if found: tools[name]=found
    versions={}
    for name in ('pdfplumber','pypdfium2','PyMuPDF','Pillow','jsonschema','PyYAML'):
        try: versions[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: pass
    return tools, {'path':str(path.resolve()),'provided':path.is_file(),'tools':tools,
                    'python':platform.python_version(),'packages':versions,'issues':issues}


def input_documents(case, case_path, task_path, explicit=None):
    bases=[Path(case_path).parent,Path(task_path).parent,Path.cwd(),Path('/input'),Path('/app/work')]
    values=[]
    def walk(obj, inherited_password=None):
        if isinstance(obj,dict):
            password=obj.get('password',inherited_password)
            for key,v in obj.items():
                if key not in ('output_contract','password'): walk(v,password)
        elif isinstance(obj,list):
            for v in obj: walk(v,inherited_password)
        elif isinstance(obj,str) and obj.lower().endswith('.pdf'):
            values.append((obj,inherited_password))
    walk(case,case.get('password'))
    if explicit: values=[(v,case.get('password')) for v in explicit]
    missing=[]; found=[]; seen=set()
    for value,password in values:
        if re.match(r'https?://',value): missing.append({'source':value,'reason':'Runtime URL downloads are disabled'}); continue
        raw=Path(value)
        paths=[raw] if raw.is_absolute() else [b/raw for b in bases]
        actual=next((p.resolve() for p in paths if p.is_file()),None)
        if actual is None: missing.append({'source':value,'reason':'Referenced PDF is absent'}); continue
        if str(actual) not in seen:
            seen.add(str(actual)); found.append({'path':str(actual),'password':password,'discovery':'case_reference'})
    if not values:
        for base in bases[:2]:
            if base.exists():
                for p in sorted(base.rglob('*.pdf')):
                    if any(part in ('output','runs','.git','submission') for part in p.parts): continue
                    actual=str(p.resolve())
                    if actual not in seen:
                        seen.add(actual);found.append({'path':actual,'password':case.get('password'),'discovery':'input_directory_fallback'})
    return found, missing


class Recorder:
    def __init__(self, output, resume=False):
        self.output=Path(output); self.started=time.monotonic(); self.ran_at=timestamp(); self.index=0
        self.log=self.output/'execution/run.log'; self.trace=self.output/'trace/trace.jsonl'
        self.log.parent.mkdir(parents=True,exist_ok=True);self.trace.parent.mkdir(parents=True,exist_ok=True)
        if resume and self.trace.is_file():
            rows=[json.loads(line) for line in self.trace.read_text(encoding='utf-8').splitlines() if line.strip()]
            self.index=max((r.get('step_order',0) for r in rows),default=0)
            manifest=self.output/'arm_manifest.json'
            if manifest.is_file():
                prior=json.loads(manifest.read_text(encoding='utf-8')).get('execution',{})
                self.ran_at=prior.get('ran_at',self.ran_at)
                elapsed=(datetime.datetime.now(datetime.timezone.utc)-datetime.datetime.fromisoformat(self.ran_at)).total_seconds()
                self.started=time.monotonic()-max(0,elapsed)
        else:
            self.log.write_text('',encoding='utf-8');self.trace.write_text('',encoding='utf-8')
    def event(self, kind, title, **fields):
        self.index+=1
        row={'step_order':self.index,'step_type':kind,'timestamp':timestamp(),'title':title,**fields}
        with self.trace.open('a',encoding='utf-8') as h: h.write(json.dumps(row,ensure_ascii=False)+'\n')
        with self.log.open('a',encoding='utf-8') as h: h.write(row['timestamp']+' '+kind+' '+title+'\n')
        print(title,flush=True)
    def artifact(self, relative):
        p=self.output/relative
        self.event('artifact','Wrote '+relative,artifact_path=relative,body='sha256='+sha256(p))
    def manifest(self, characterization, exit_code=0):
        artifacts=[]
        for name in ('result.json','parsed.json','characterization.json','execution/results/quality.json','execution/results/schema_validation.json','execution/results/visual_review.json','execution/results/finalization.json'):
            p=self.output/name
            if p.is_file(): artifacts.append({'id':name.replace('/','_').replace('.','_'),'path':name,'type':'data',
                                               'format':'json','checksum_sha256':sha256(p)})
        manifest={'arm_version':'1.1','paper':{'title':'Runtime scientific document parsing',
                   'challenge_id':'product-arena-08-3027d350'},'entrypoint':'src/reproduce.py',
                   'characterization':{'path':'characterization.json'},'trace':'trace/trace.jsonl',
                   'execution':{'log_path':'execution/run.log','ran_at':self.ran_at,'wall_time_s':round(time.monotonic()-self.started,4),
                                'ran_by':'agent:weekly-skill','exit_code':exit_code,'artifacts':artifacts},
                   'expected_outputs':[{'name':'Structured document parsing','type':'data','produced_by':['result_json'],'comparison_method':'json_diff'}],
                   'handoff':{'status':'partial' if characterization.get('issues') else 'complete',
                              'next_suggestion':'Inspect pending visual samples and unresolved contract fields before declaring success'}}
        write_json(self.output/'arm_manifest.json',manifest)

