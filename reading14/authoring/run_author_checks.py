"""Run actual author checks with Python network connections denied; record results."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
SKILL=ROOT/'submission'
RUN=ROOT/'authoring/public-example'


def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def load(p): return json.loads(p.read_text(encoding='utf-8'))
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    RUN.mkdir(parents=True,exist_ok=True)
    guard=RUN/'network_guard';guard.mkdir(exist_ok=True)
    (guard/'sitecustomize.py').write_text("import sys\ndef deny(event,args):\n    if event in ('socket.connect','socket.getaddrinfo'): raise RuntimeError('Author offline check denied network: '+event)\nsys.addaudithook(deny)\n",encoding='utf-8')
    env=dict(os.environ);env['PYTHONPATH']=str(guard)+os.pathsep+env.get('PYTHONPATH','');env['PYTHONUTF8']='1';env['PYTHONDONTWRITEBYTECODE']='1'
    report={'scope':'Author examples and engineering regressions only; not official evaluation or baseline comparison','started_utc':now(),'checks':[],
            'offline_method':'Python audit hook rejects socket.connect and socket.getaddrinfo in these Python processes and their Python children. Not an OS firewall isolation claim.',
            'official_cases_available':False,'official_score':None}
    def run(name,args):
        start=now();clock=time.monotonic()
        p=subprocess.run([sys.executable,'-X','utf8','-B',*map(str,args)],cwd=ROOT.parent,env=env,capture_output=True,text=True,encoding='utf-8',timeout=90)
        output=p.stdout+p.stderr;(RUN/(name+'.log')).write_text(output,encoding='utf-8')
        record={'name':name,'started_utc':start,'duration_seconds':round(time.monotonic()-clock,4),'exit_code':p.returncode,'command':[str(x).replace(str(ROOT),'$READING14') for x in args],
                'stdout_stderr_sha256':hashlib.sha256(output.encode('utf-8')).hexdigest(),'output':output.replace(str(ROOT),'$READING14')}
        match=re.search(r'Ran (\d+) tests?',output)
        if match: record['tests_run']=int(match.group(1))
        report['checks'].append(record)
        if p.returncode: raise RuntimeError(name+' failed; see '+str(RUN/(name+'.log')))
    try:
        run('core-tests',[ROOT/'authoring/test_core.py'])
        run('intake-tests',[ROOT/'authoring/test_intake.py'])
        run('prepare-example',[SKILL/'examples/prepare.py'])
        run('intake-example',[SKILL/'scripts/intake.py','--case',SKILL/'examples/case.json','--work',RUN/'work'])
        cmd=[SKILL/'scripts/run.py','--case',SKILL/'examples/case.json','--work',RUN/'work','--output',RUN/'output','--draft',SKILL/'examples/draft.json']
        run('export-example',cmd)
        run('validate-example',[RUN/'output/validate.py','--output',RUN/'output','--strict'])
        before={p.relative_to(RUN/'output').as_posix():digest(p) for p in (RUN/'output').rglob('*') if p.is_file() and '__pycache__' not in p.parts}
        run('repeat-export-example',cmd)
        changed=[path for path,h in before.items() if digest(RUN/'output'/path)!=h]
        report['repeat_export']={'byte_identical':not changed,'files_checked':len(before),'changed':changed}
        if changed: raise RuntimeError('Repeated output differs')
        report['real_example']=load(RUN/'output/qc.json')['metrics']
        report['example_source_sha256']=digest(SKILL/'examples/source.txt')
        report['validation']=load(RUN/'output/validation.json')
        report['passed']=True
    except Exception as exc:
        report['passed']=False;report['failure']=str(exc)
    report['finished_utc']=now()
    report['code_sha256']={p.name:digest(p) for p in sorted((SKILL/'scripts').glob('*.py'))}
    (RUN/'author_checks.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if report['passed']:
        (SKILL/'docs/author_checks.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('checks','code_sha256')},ensure_ascii=False))
    raise SystemExit(0 if report['passed'] else 1)


if __name__=='__main__':main()
