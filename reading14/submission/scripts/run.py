"""Export incrementally from host-agent reviewed claims; never calls a model/network."""
import argparse
import copy
import datetime
import json
import shutil
from pathlib import Path
from contracts import project, write_json
from core import process, digest, VERSION
from serialize import dataset, jsonld, trig


def load(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def rows(path): return [json.loads(x) for x in Path(path).read_text(encoding='utf-8').splitlines() if x.strip()]
def jsonl(path, records): Path(path).write_text(''.join(json.dumps(x,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n' for x in records),encoding='utf-8')


def md(text): return str(text).replace('|','\\|').replace('\n',' ')


def reports(out,result,coverage,contract_errors):
    q=result['qc']; m=q['metrics']; evidence={e['evidence_id']:e for e in result['evidence']}
    lines=['# QC report','',f"Assertions: {m['assertion_count']} | Evidence binding: {m['evidence_binding_rate']} | QC pass rate: {m['pass_rate']}",'',
           'Pass rate = assertions with zero recorded issues / all exported unique assertions. Empty denominators are null, never 100%.',
           'Counts are affected assertions per category; one assertion can occur in several categories. Semantic review is model-assisted, not an automatic truth proof.','',
           '| Category | Count |','|---|---|']
    lines += [f'| {k} | {v} |' for k,v in m['counts'].items()]
    lines += ['','| Assertion | Result | Basis |','|---|---|---|']
    for item in q['items']:
        issues=item['issues'] or [{'category':'pass','reason':'Mechanical checks and recorded semantic review passed'}]
        for issue in issues: lines.append(f"| {item['assert_id']} | {issue['category']} | {md(issue['reason'])} |")
    (out/'qc_report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    sample=['# Assertion examples from this run','', 'Runtime examples from supplied material; not a prepared formal-test answer. If fewer than 20 supported assertions exist, report the shortfall; never invent examples.','']
    for i,a in enumerate(result['assertions'][:20],1):
        sample.extend([f"## {i}. {a['claim_text']}",f"- ID: {a['assert_id']}",f"- Subject / relation / object: {md(a['subject']['label'])} / {a['predicate']['relation']} / {md(a['object'])}",f"- Qualifiers: {md(a['qualifiers'])}",f"- Falsifier: {a['falsification_test']}"])
        for eid in a['evidence_ids']:
            e=evidence[eid]; sample.extend([f"- Evidence: {md(e['quote'])}",f"- Source: {e['paper_id']} version {e['paper_version']}; {md(e['location'])}"])
        sample.append('')
    (out/'samples').mkdir(exist_ok=True); (out/'samples/20_assertions.md').write_text('\n'.join(sample)+'\n',encoding='utf-8')
    lines=['# Extraction report','',f"Assertions: **{m['assertion_count']}**; evidence binding: **{m['evidence_binding_rate']}**; QC pass rate: **{m['pass_rate']}**.",'',
           f"Status: {result['status']}. Verbatim rate: {m['verbatim_rate']}; three-role coverage: {m['role_coverage_rate']}.",'',
           '## Coverage and limits',json.dumps(coverage,ensure_ascii=False,indent=2),'',
           '## Outstanding items / handoff', *['- '+md(x) for x in result['uncertainty']],
           *['- Contract: '+md(x) for x in contract_errors],'',
           '## Three source-chain checks','Automated traversal below. The host agent must inspect the actual source and record its own confirmation in review.json; no human review is claimed.','']
    for a in result['assertions'][:3]:
        evs=[evidence[eid] for eid in a['evidence_ids']]
        lines.append(f"- {a['assert_id']} → "+'; '.join(f"{e['evidence_id']} → {e['location']} → {e['paper_id']} → {e['paper_version']}" for e in evs))
    lines.extend(['','## Reuse','Parse assertions.jsonl and evidence.jsonl as UTF-8 JSON lines; use IDs to join. np/nanopublications.jsonld is expanded JSON-LD; np/nanopublications.trig uses named graphs. No network contexts are needed.'])
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def build(case,work,out,draft_path=None,cv_path=None,mapping_path=None):
    work=Path(work); out=Path(out); out.mkdir(parents=True,exist_ok=True)
    case=load(case); inventory=load(work/'sources.json'); paras=rows(work/'paragraphs.jsonl')
    draft=load(draft_path) if draft_path else {'sources':[],'assertions':[],'coverage':{'complete':False,'scope':'intake checkpoint; semantic extraction pending'}}
    cv=load(cv_path or Path(__file__).resolve().parents[1]/'cv/relations.json')
    result=process(draft,paras,inventory,cv)
    state_path=work/'run_state.json'
    if state_path.exists(): state=load(state_path)
    else:
        state={'extracted_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'input_digest':digest(case)}; write_json(state_path,state)
    if state['input_digest']!=digest(case): raise ValueError('Work directory belongs to a different case; use a new work directory')
    result['publication_info']['extracted_at']=state['extracted_at']
    result['publication_info']['creator']='nanopublication-evidence-skill/'+VERSION
    coverage=draft.get('coverage',{}); candidates=rows(work/'candidates.jsonl')
    ids={c['candidate_id'] for c in candidates}; reviewed=set(coverage.get('reviewed_candidate_ids',[]))
    excluded={c['candidate_id'] for c in coverage.get('excluded',[]) if c.get('reason')}
    missing=ids-reviewed-excluded
    uncertainty=list(inventory.get('issues',[]))+draft.get('uncertainty',[])
    if not coverage.get('complete') or missing: uncertainty.append({'type':'coverage','unreviewed_candidate_count':len(missing),'reason':'Coverage not complete or decisions missing; continue at work/candidates.jsonl'})
    if (reviewed|excluded)-ids: uncertainty.append({'type':'coverage','reason':'Unknown reviewed/excluded candidate IDs'})
    if result['qc']['metrics']['passed'] != len(result['assertions']): uncertainty.append({'type':'qc','reason':'Flagged assertions retained; repair draft.json using qc_report.md'})
    if len(result['assertions'])<20: uncertainty.append({'type':'sample_shortfall','available':len(result['assertions']),'target':20,'reason':'No claims invented to satisfy quota'})
    result['case_id']=case.get('case_id','not_reported'); result['sources']=result['publication_info']['sources']
    result['status']='blocked' if not result['assertions'] else 'partial' if uncertainty else 'success'
    result['uncertainty']=uncertainty; result['coverage']=coverage
    result['change_records'].extend(draft.get('change_records',[]))
    contract=case.get('output_contract',{}); mapping=load(mapping_path) if mapping_path else {}
    contract_result,errors=project(result,contract,mapping)
    if errors:
        result['status']='partial' if result['assertions'] else 'blocked'
        result['uncertainty'].append({'type':'contract','errors':errors,'handoff':'Supply --mapping with exact destination/source JSON pointers; do not rename the contract'})
        contract_result,errors=project(result,contract,mapping)
    write_json(out/'contract.json',contract); write_json(out/'canonical.json',result); write_json(out/'result.json',contract_result)
    write_json(out/'mapping.json',mapping)
    write_json(out/'pubinfo.json',result['publication_info']); write_json(out/'qc.json',result['qc']); write_json(out/'contract_validation.json',{'valid':not errors,'errors':errors})
    jsonl(out/'assertions.jsonl',result['assertions']); jsonl(out/'evidence.jsonl',result['evidence'])
    jsonl(out/'source_paragraphs.jsonl',paras)
    (out/'cv').mkdir(exist_ok=True); write_json(out/'cv/relations.json',cv)
    graphs=dataset(result); (out/'np').mkdir(exist_ok=True)
    write_json(out/'np/nanopublications.jsonld',jsonld(graphs)); (out/'np/nanopublications.trig').write_text(trig(graphs),encoding='utf-8')
    # Export independent local validator and its exact dependencies.
    (out/'_validator').mkdir(exist_ok=True)
    scripts=Path(__file__).resolve().parent
    for file in ('validate.py','core.py','contracts.py','serialize.py'):
        shutil.copyfile(scripts/file,out/('_validator/'+file))
    (out/'validate.py').write_text("import runpy,sys\nfrom pathlib import Path\nsys.path.insert(0,str(Path(__file__).resolve().parent/'_validator'))\nrunpy.run_module('validate',run_name='__main__')\n",encoding='utf-8')
    reports(out,result,coverage,errors)
    print(json.dumps({'status':result['status'],**result['qc']['metrics'],'contract_errors':errors},ensure_ascii=False))
    return result


def main():
    p=argparse.ArgumentParser(); p.add_argument('--case',required=True); p.add_argument('--work',required=True); p.add_argument('--output',required=True)
    p.add_argument('--draft'); p.add_argument('--cv'); p.add_argument('--mapping'); args=p.parse_args()
    build(args.case,args.work,args.output,args.draft,args.cv,args.mapping)


if __name__=='__main__': main()
