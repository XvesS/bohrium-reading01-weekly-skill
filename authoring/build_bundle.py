"""Package the offline Skill with measured author validation, never formal answers."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SKILL=ROOT/'submission'
sys.path.insert(0,str(SKILL/'src'))
from contracts import write_json


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sanitize(value):
    if isinstance(value,dict):return {k:sanitize(v) for k,v in value.items()}
    if isinstance(value,list):return [sanitize(v) for v in value]
    if isinstance(value,str):
        value=re.sub(r'\b(?:asp_[A-Za-z0-9]+|gh[pousr]_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+)\b','[REDACTED_CREDENTIAL]',value)
        value=value.replace(str(ROOT),'$AUTHOR_WORKSPACE').replace(str(Path.home()),'$AUTHOR_HOME')
    return value


def native_validation_excerpt():
    thread=os.environ.get('CODEX_THREAD_ID')
    if not thread:return []
    candidates=list((Path.home()/'.codex/sessions').rglob('*'+thread+'*.jsonl'))
    if not candidates:return []
    source=max(candidates,key=lambda p:p.stat().st_mtime)
    rows=[];calls={};outputs={}
    for raw in source.read_text(encoding='utf-8').splitlines():
        row=json.loads(raw);p=row.get('payload',{})
        if row.get('type')!='response_item':continue
        typ=p.get('type')
        if typ in ('function_call','custom_tool_call'):
            code=p.get('input',p.get('arguments',''))
            if any(x in code for x in ('test_end_to_end.py','test_regressions.py','quick_validate.py','--verify-idempotence','view_image')):
                calls[p['call_id']]={'timestamp':row.get('timestamp'),'type':typ,'name':p.get('name'),
                                     'call_id':p['call_id'],'input':code}
        elif typ in ('function_call_output','custom_tool_call_output'):
            outputs[p.get('call_id')]={'timestamp':row.get('timestamp'),'type':typ,'call_id':p.get('call_id'),'output':p.get('output')}
    for call_id,call in list(calls.items())[-12:]:
        if call_id not in outputs:continue
        # Exact selected native payloads, with credential/local-path redaction.
        pair=[sanitize(call),sanitize(outputs[call_id])]
        if len(json.dumps(pair,ensure_ascii=False).encode('utf-8'))<180000:rows.extend(pair)
    while len(json.dumps(rows,ensure_ascii=False).encode('utf-8'))>400000:rows=rows[2:]
    return rows


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--run',required=True);args=parser.parse_args()
    run=(ROOT/args.run).resolve();summary=json.loads((run/'run_summary.json').read_text(encoding='utf-8'))
    if summary.get('failure') or len(summary.get('cases',[]))!=4:raise SystemExit('A complete four-example author run is required')
    results=SKILL/'execution/results';results.mkdir(parents=True,exist_ok=True)
    (SKILL/'trace').mkdir(exist_ok=True)
    measured=[];characters=[];logs=[];trace=[];step=0
    for case in summary['cases']:
        output=run/case['case_id']/'output'
        result=json.loads((output/'result.json').read_text(encoding='utf-8'))
        quality=json.loads((output/'execution/results/quality.json').read_text(encoding='utf-8'))
        validation=json.loads((output/'execution/results/schema_validation.json').read_text(encoding='utf-8'))
        if not validation['valid'] or not quality['idempotence'].get('equal'):raise SystemExit('Failed author schema or idempotence gate')
        if not all(c['passes_2pct'] for c in quality['coverage']):raise SystemExit('Unexplained >2% coverage discrepancy')
        measured.append({'case_id':case['case_id'],'label':'author-generated example, not a formal case',
            'status':result['status'],'blocks':len(result['blocks']),'tables':len(result['tables']),'equations':len(result['equations']),
            'schema_validation':validation,'idempotence':quality['idempotence'],'coverage':quality['coverage'],
            'source_pdf_sha256':[d['sha256'] for d in result['metadata']['documents']],
            'actual_result_sha256':digest(output/'result.json'),'uncertainty':sanitize(result['uncertainty']),
            'artifact_note':'Full example results remain in author workspace; only measured validation is distributed'})
        char=json.loads((output/'characterization.json').read_text(encoding='utf-8'))
        characters.append({'case_id':case['case_id'],**sanitize(char)})
        logs.append('=== AUTHOR EXAMPLE '+case['case_id']+' ===\n'+(output/'execution/run.log').read_text(encoding='utf-8'))
        # Retain real event times/tool pairs, omitting artifact rows pointing to
        # full example answers intentionally not included in the Skill bundle.
        for raw in (output/'trace/trace.jsonl').read_text(encoding='utf-8').splitlines():
            row=json.loads(raw)
            if row['step_type']=='artifact':continue
            step+=1;row['step_order']=step
            if 'tool_call_id' in row:row['tool_call_id']=case['case_id']+':'+row['tool_call_id']
            trace.append(sanitize(row))
    report={'scope':'Measured author validation on generated PDFs; not official tests, prepared answers or scores',
            'started_utc':summary['started_utc'],'finished_utc':summary['finished_utc'],'cases':measured,
            'fixture_repairs':summary.get('fixture_repairs',[]),
            'offline_method':'Each CLI ran with Python network audit denial; local renderer/OCR only. No claim of OS network isolation.',
            'formal_cases_available':False,'official_score':None}
    write_json(results/'author_validation.json',report)
    comparison=json.loads((ROOT/'authoring/runs/evidence/article_two_column_layout_comparison.json').read_text(encoding='utf-8'))
    write_json(results/'layout_comparison.json',comparison)
    visual=ROOT/'authoring/runs/evidence/visual_review.json'
    if not visual.is_file():raise SystemExit('Actual visual review record is required')
    shutil.copyfile(visual,results/'visual_review.json')
    write_json(SKILL/'characterization.json',{'scope':'Author-generated examples, not formal input characterization',
               'documents':characters,'failure_modes':[
                  {'condition':'Unreadable encryption, unsupported rotated layout, unreliable OCR or schema mapping',
                   'symptom':'Explicit blocked/partial with anchors and reasons','evidence_artifact':'author-validation'}],
               'deviations_from_paper':[],'envelope':[],'sensitivity':[]})
    native=native_validation_excerpt()
    (SKILL/'trace/raw_messages.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in native),encoding='utf-8')
    write_json(SKILL/'trace/provenance.json',{'source':'Native Codex tool-call/output records for selected validation actions',
        'selection':'Up to 12 completed validation/render invocation pairs from the current authoring segment',
        'redactions':['Credentials','author filesystem prefix','system/developer messages and non-user-facing reasoning excluded'],
        'is_full_model_trajectory':False,'row_count':len(native),'program_trace':'trace.jsonl contains actual parser program events'})
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    for relative in ['execution/results/author_validation.json','execution/results/layout_comparison.json','execution/results/visual_review.json','characterization.json']:
        step+=1;trace.append({'step_order':step,'step_type':'artifact','timestamp':now,'title':'Packaged measured author evidence '+relative,
                             'artifact_path':relative,'body':'sha256='+digest(SKILL/relative)})
    (SKILL/'trace/trace.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in trace),encoding='utf-8')
    (SKILL/'execution/run.log').write_text(sanitize('\n'.join(logs))+'\n'+now+' Packaged measured author evidence\n',encoding='utf-8')
    artifacts=[{'id':ident,'path':path,'type':'data','format':'json','checksum_sha256':digest(SKILL/path)} for ident,path in
        [('author-validation','execution/results/author_validation.json'),('layout-comparison','execution/results/layout_comparison.json'),
         ('visual-review','execution/results/visual_review.json'),('characterization','characterization.json')]]
    started=datetime.datetime.fromisoformat(summary['started_utc'])
    manifest={'arm_version':'1.1','paper':{'title':'Reading01 scientific PDF parsing Skill','challenge_id':'product-arena-08-3027d350'},
        'entrypoint':'src/reproduce.py','environment':{'dependencies':'README.md','python_version':sys.version.split()[0],'gpu_required':False},
        'expected_outputs':[{'name':'Actual author validation of parsing Skill','type':'data','produced_by':['author-validation'],'comparison_method':'custom'}],
        'execution':{'log_path':'execution/run.log','ran_at':summary['started_utc'],'wall_time_s':(datetime.datetime.fromisoformat(now)-started).total_seconds(),
                     'ran_by':'agent:Codex','exit_code':0,'artifacts':artifacts},
        'trace':'trace/trace.jsonl','characterization':{'path':'characterization.json'},
        'skills_used':[{'skill_id':'weekly-skill','version':'1.0.0'}],
        'provenance':{'created_by':'mixed','toolchain':'Codex, original Python scripts, installed PDF/OCR tools'},
        'handoff':{'status':'partial','next_suggestion':'Install SKILL.md and run on platform-provided original cases; official evaluation pending',
                   'modality_notes':{'execution':'Actual author-generated examples only; no formal test outputs are bundled',
                                     'trace':'Program events plus explicitly filtered native author tool trace; no fabricated cost or model reasoning'}}}
    write_json(SKILL/'arm_manifest.json',manifest)
    import jsonschema
    for obj,name in [(manifest,'arm-manifest'),(json.loads((SKILL/'characterization.json').read_text()),'characterization')]:
        schema=json.loads((ROOT/f'authoring/schemas_{name}_v1.json').read_text(encoding='utf-8'));jsonschema.validate(obj,schema)
    trace_schema=json.loads((ROOT/'authoring/schemas_trace-step_v1.json').read_text(encoding='utf-8'))
    for row in trace:jsonschema.validate(row,trace_schema)
    files=[]
    for p in sorted(SKILL.rglob('*')):
        if p.is_symlink():raise SystemExit('No symlinks: '+str(p))
        if not p.is_file() or '__pycache__' in p.parts:continue
        raw=p.read_bytes();raw.decode('utf-8')
        if len(raw)>500000:raise SystemExit('Per-file resource limit exceeded: '+str(p))
        if re.search(rb'\b(?:asp_[a-zA-Z0-9]{20,}|ghp_[a-zA-Z0-9]{20,}|github_pat_[a-zA-Z0-9_]{20,})',raw):raise SystemExit('Credential scan failed')
        files.append((p,raw))
    total=sum(len(raw) for _,raw in files)
    if len(files)>50 or total>2000000:raise SystemExit('Resource cap exceeded')
    dist=ROOT/'dist';dist.mkdir(exist_ok=True);archive=dist/'weekly-skill-arm.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
        for p,_ in files:z.write(p,p.relative_to(SKILL).as_posix())
    audit={'file_count':len(files),'total_utf8_bytes':total,'largest_file_bytes':max(len(raw) for _,raw in files),
           'symlinks':0,'non_utf8_files':0,'zip_sha256':digest(archive),'zip_bytes':archive.stat().st_size,
           'arm_schemas_valid':True,'native_validation_excerpt_rows':len(native)}
    write_json(ROOT/'authoring/package_audit.json',audit);print(json.dumps(audit,indent=2))


if __name__=='__main__':main()
