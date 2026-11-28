#!/usr/bin/env python3
"""Parse -> structure -> anchor. Runtime never downloads, installs, or calls an LLM."""
import argparse
import copy
import hashlib
import json
import random
import shutil
import sys
import time
from pathlib import Path
from contracts import canonical_payload, contract_schema, field_schema, field_types, write_json
from runtime import Recorder, input_documents, offline_guard, resources, sha256
from validate_result import check


def args_parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--case',default='/input/case.json');p.add_argument('--task',default='task.md')
    p.add_argument('--resources',default='environment/resources.yaml');p.add_argument('--output',default='/app/output')
    p.add_argument('--work',default='/app/work');p.add_argument('--pdf',action='append')
    p.add_argument('--inspect',action='store_true');p.add_argument('--offline',action='store_true')
    p.add_argument('--verify-idempotence',action='store_true');p.add_argument('--timeout',type=float,default=700)
    p.add_argument('--finalize',action='store_true',help='Revalidate an evidence-grounded agent-edited result.json')
    return p


def canonical_hash(result):
    material={k:result.get(k) for k in ('case_id','blocks','tables','equations','figures','sections','references','characterization')}
    return hashlib.sha256(json.dumps(material,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def parse(case, documents, missing, tools, work, deadline, recorder=None):
    from pdf_backend import extract_document
    from structure import build_document
    result={'case_id':case.get('case_id',case.get('id')),'status':'partial','blocks':[],'tables':[],'equations':[],
            'figures':[],'sections':[],'references':[],'headers':[],'footers':[],'footnotes':[],
            'evidence':[],'uncertainty':[],'change_records':[],'metadata':{'documents':[]},'reading_order':[],
            'characterization':{'documents':[],'issues':[]},'quality':{'coverage':[]}}
    for item in missing: result['uncertainty'].append({'kind':'missing_input',**item})
    for index,item in enumerate(documents,1):
        document_id=f'd{index:03d}'
        if time.monotonic()>deadline:
            result['uncertainty'].append({'kind':'budget_exhausted','source':item['path'],'reason':'Document was not processed'});continue
        if recorder: recorder.event('tool_call','Extracting PDF '+Path(item['path']).name,tool_call_id=document_id,
                                    tool_name='extract_document',tool_args={'path':item['path'],'document_id':document_id})
        try:
            doc=extract_document(item['path'],password=item.get('password'),tools=tools,work_dir=str(Path(work)/document_id),deadline=deadline)
        except Exception as exc:
            doc={'pages':[],'issues':[{'kind':'extraction_failed','reason':f'{type(exc).__name__}: {exc}'}],'backend':'unavailable'}
        if recorder: recorder.event('tool_result',f"Extracted {len(doc.get('pages',[]))} pages from {document_id}",
                                    tool_call_id=document_id,tool_output={'pages':len(doc.get('pages',[])),'issues':doc.get('issues',[])})
        result['metadata']['documents'].append({'document_id':document_id,'source':item['path'],
             'sha256':sha256(item['path']),'backend':doc.get('backend'),'metadata':doc.get('metadata',{}),'discovery':item['discovery']})
        for issue in doc.get('issues',[]):result['uncertainty'].append({'document_id':document_id,**issue})
        try: structured=build_document(doc,document_id)
        except Exception as exc:
            result['uncertainty'].append({'document_id':document_id,'kind':'structure_failed','reason':f'{type(exc).__name__}: {exc}'})
            if recorder: recorder.event('error','Structure failed for '+document_id,body=str(exc))
            continue
        result['blocks'].extend(structured['blocks']);result['tables'].extend(structured['tables']);result['figures'].extend(structured['figures'])
        result['quality']['coverage'].extend(structured['coverage'])
        document_info={'document_id':document_id,'page_count':doc.get('metadata',{}).get('page_count',len(structured['pages'])),
                       'processed_page_count':len(structured['pages']),'pages':structured['pages'],
                       'encrypted':bool(doc.get('encrypted')),'scanned':any(not p['has_text_layer'] for p in structured['pages']),
                       'table_count':len(structured['tables']),
                       'equation_count':sum(b['kind']=='equation' for b in structured['blocks']),
                       'reference_entries':sum(b['kind']=='reference' for b in structured['blocks']),
                       'reference_count_method':'Heuristic reference blocks; not an asserted bibliographic ground truth'}
        result['characterization']['documents'].append(document_info)
        for p in structured['pages']:
            for issue in p['issues']:result['uncertainty'].append({'document_id':document_id,'page':p['page'],**issue})
            if not any(b['page']==p['page'] for b in structured['blocks']):
                result['uncertainty'].append({'document_id':document_id,'page':p['page'],'kind':'unreadable',
                                             'bbox':[0,0,p['width'],p['height']],'reason':'No text recovered on this physical page'})
        for coverage in structured['coverage']:
            if not coverage['passes_2pct']: result['uncertainty'].append({'kind':'coverage_gap',**coverage})
        result['change_records'].append({'operation':'geometry_reading_order','document_id':document_id,
                 'description':'Retained glyphs; changed block sequence by column and spanning band; margins separated',
                 'details_path':'execution/results/reading_order.json'})
        if recorder:
            # Honest checkpoint after each document; a later timeout does not erase useful work.
            write_json(recorder.output/'parsed.json',result)
    for b in result['blocks']:
        if b['kind']=='equation':result['equations'].append(b)
        if b['kind'].endswith('_heading') or b['kind']=='title':result['sections'].append(b)
        for kind,key in [('reference','references'),('header','headers'),('footer','footers'),('footnote','footnotes')]:
            if b['kind']==kind:result[key].append(b)
        if b.get('unreadable'):result['uncertainty'].append({'kind':'unreadable','block_id':b['block_id'],'page':b['page'],
                                                         'reason':b['unreadable_reason'],'fonts':b.get('suspect_fonts',[])})
        result['evidence'].append({k:b[k] for k in ('document_id','block_id','page','bbox')})
        if b['kind'] not in ('header','footer','footnote'):result['reading_order'].append(b['block_id'])
    for t in result['tables']+result['figures']:
        result['evidence'].append({k:t[k] for k in ('document_id','block_id','page','bbox')})
    result['text']='\n\n'.join(b['text'] for b in result['blocks'] if b['kind'] not in ('header','footer','footnote'))
    result['captions']=[b for b in result['blocks'] if b['kind']=='caption']
    result['abstract']=[b for b in result['blocks'] if b['kind']=='abstract']
    result['authors']=[b for b in result['blocks'] if b['kind']=='front_matter']
    result['affiliations']=[b for b in result['blocks'] if b['kind']=='affiliation']
    result['characterization']['issues']=copy.deepcopy(result['uncertainty'])
    result['status']='blocked' if not result['blocks'] else 'partial' if result['uncertainty'] else 'success'
    return result


def sample_checks(result, documents, output, tools):
    from pdf_backend import render_crop
    rng=random.Random(str(result['case_id']))
    blocks=[b for b in result['blocks'] if b.get('text')]
    by_id={b['block_id']:b for b in blocks}
    samples=[]
    for b in rng.sample(blocks,min(5,len(blocks))):
        item=documents[int(b['document_id'][1:])-1]
        relative=f"execution/results/crops/{b['block_id']}.png"
        dest=output/relative;dest.parent.mkdir(parents=True,exist_ok=True)
        try: render=render_crop(item['path'],b['page'],b['bbox'],str(dest),password=item.get('password'),tools=tools)
        except Exception as exc: render={'error':f'{type(exc).__name__}: {exc}'}
        samples.append({'block_id':b['block_id'],'page':b['page'],'bbox':b['bbox'],'text':b['text'],
                        'crop_path':relative if dest.is_file() else None,'render':render,'visual_review':'pending'})
    body=[by_id[x] for x in result['reading_order'] if x in by_id]
    transitions=[{'from':a['block_id'],'to':b['block_id'],'from_text':a['text'],'to_text':b['text'],
                  'from_page':a['page'],'to_page':b['page'],'visual_review':'pending'} for a,b in zip(body,body[1:])
                 if a['column']!=b['column'] or a['page']!=b['page']]
    return {'bbox_samples':samples,'order_samples':rng.sample(transitions,min(3,len(transitions))),
            'method':'Seeded sampling; crops are actual PDF renders. Visual review must be recorded after inspection, never assumed.'}


def main():
    a=args_parser().parse_args()
    if a.offline: offline_guard()
    output=Path(a.output).resolve();work=Path(a.work).resolve();output.mkdir(parents=True,exist_ok=True);work.mkdir(parents=True,exist_ok=True)
    case_path=Path(a.case)
    try: case=json.loads(case_path.read_text(encoding='utf-8-sig'))
    except Exception as exc:
        write_json(output/'result.json',{'case_id':None,'status':'blocked','evidence':[],'uncertainty':[{'kind':'case_unreadable','reason':str(exc)}],'change_records':[]})
        print('Cannot read actual case.json:',type(exc).__name__);return 2
    if not isinstance(case,dict):raise ValueError('case.json must be an object')
    print('CASE FIELD TYPES '+json.dumps(field_types(case),ensure_ascii=False),flush=True)
    schema,contract_notes=contract_schema(case.get('output_contract'))
    print('OUTPUT CONTRACT FIELD TYPES '+json.dumps(field_types(case.get('output_contract',{})),ensure_ascii=False),flush=True)
    task=Path(a.task);task_text=task.read_text(encoding='utf-8-sig') if task.is_file() else ''
    tools,inventory=resources(a.resources)
    docs,missing=input_documents(case,a.case,a.task,a.pdf)
    inspection={'case_field_types':field_types(case),'output_contract':case.get('output_contract'),
                'task':task_text,'resources':inventory,'documents':[{k:v for k,v in d.items() if k!='password'} for d in docs],
                'missing':missing,'contract_notes':contract_notes}
    write_json(output/'execution/results/input_inspection.json',inspection);write_json(output/'contract.json',schema)
    if a.inspect:
        print(json.dumps(inspection,ensure_ascii=False,indent=2));return 0
    if a.finalize:
        result=json.loads((output/'result.json').read_text(encoding='utf-8'))
        source=json.loads((output/'parsed.json').read_text(encoding='utf-8')) if (output/'parsed.json').is_file() else None
        report=check(result,case,source);write_json(output/'execution/results/schema_validation.json',report)
        recorder=Recorder(output,resume=True)
        recorder.event('observation','Revalidated edited runtime result',body=json.dumps({'valid':report['valid'],'errors':report['errors']},ensure_ascii=False))
        if not report['valid']:
            result['status']='partial' if (source or result).get('blocks') else 'blocked'
            issue={'kind':'final_validation_failed','reason':'Edited result failed contract/source-anchor validation','errors':report['errors']}
            if issue not in result['uncertainty']:result['uncertainty'].append(issue)
            write_json(output/'result.json',result)
        characterization=json.loads((output/'characterization.json').read_text(encoding='utf-8')) if (output/'characterization.json').is_file() else {}
        characterization['issues']=copy.deepcopy(result.get('uncertainty',[]))
        write_json(output/'characterization.json',characterization)
        write_json(output/'execution/results/finalization.json',{'schema_valid':report['valid'],
                   'result_sha256':sha256(output/'result.json'),'status':result['status'],
                   'note':'Finalization validates edits against preserved source anchors; it does not invent visual-review outcomes'})
        for relative in ('result.json','characterization.json','execution/results/schema_validation.json','execution/results/finalization.json'):
            recorder.artifact(relative)
        if (output/'execution/results/visual_review.json').is_file():recorder.artifact('execution/results/visual_review.json')
        recorder.manifest(characterization,0 if report['valid'] else 2)
        print(json.dumps(report,ensure_ascii=False));return 0 if report['valid'] else 2
    recorder=Recorder(output)
    recorder.event('observation','Read actual input contract before document parsing',body=json.dumps(field_types(case)))
    partial={'case_id':case.get('case_id',case.get('id')),'status':'partial','evidence':[],'uncertainty':[{'kind':'in_progress','reason':'Initial checkpoint'}],'change_records':[]}
    canonical_payload(partial,schema);write_json(output/'result.json',partial)
    deadline=time.monotonic()+a.timeout
    result=parse(case,docs,missing,tools,work,deadline,recorder)
    if not docs: result['uncertainty'].append({'kind':'missing_input','reason':'No existing PDF found in case references or input directory'})
    result['uncertainty'].extend({'kind':'contract_note','reason':n} for n in contract_notes)
    result['quality']['resource_inventory']=inventory
    result['quality']['offline']={'python_network_blocked':a.offline,'runtime_network_calls':0,
                                  'os_network_namespace_tested':False,'note':'No network APIs/installers in runtime; subprocess tools use local files'}
    if a.verify_idempotence and docs and time.monotonic()<deadline:
        second=parse(case,docs,missing,tools,work/'repeat',deadline)
        first_hash,second_hash=canonical_hash(result),canonical_hash(second)
        result['quality']['idempotence']={'verified':True,'equal':first_hash==second_hash,'first_sha256':first_hash,'second_sha256':second_hash}
        recorder.event('observation','Idempotence comparison '+str(first_hash==second_hash),body=first_hash+' '+second_hash)
        if first_hash!=second_hash:result['uncertainty'].append({'kind':'nondeterminism','reason':'Repeated extraction structure differs; inspect both runs'})
    else:result['quality']['idempotence']={'verified':False,'reason':'Not requested or insufficient remaining time'}
    if time.monotonic()<deadline:
        result['quality'].update(sample_checks(result,docs,output,tools))
        for sample in result['quality']['bbox_samples']:
            if not sample['crop_path']:
                result['uncertainty'].append({'kind':'crop_render_failed','block_id':sample['block_id'],
                    'reason':'Source crop unavailable; inspect original PDF at recorded bbox','detail':sample['render']})
    else:result['uncertainty'].append({'kind':'budget_exhausted','reason':'No time for rendered crop sampling'})
    categories={'body':('paragraph','front_matter'),'captions':('caption',),'footnotes':('footnote',),
                'headers':('header',),'footers':('footer',),'references':('reference',),'acknowledgments':('acknowledgment',),'appendices':('appendix',)}
    result['quality']['coverage_checklist']={key:{'blocks':sum(b['kind'] in kinds for b in result['blocks']),
                                                 'state':'detected' if any(b['kind'] in kinds for b in result['blocks']) else 'not_detected_not_proof_of_absence'}
                                             for key,kinds in categories.items()}
    unknown=canonical_payload(result,schema)
    if not result['blocks']:result['status']='blocked'
    elif result['uncertainty'] or unknown:result['status']='partial'
    else:result['status']='success'
    result['characterization']['issues']=copy.deepcopy(result['uncertainty'])
    write_json(output/'parsed.json',result)
    final=copy.deepcopy(result)
    mapping_schema=field_schema(schema)
    if mapping_schema.get('additionalProperties') is False:
        keep=set(mapping_schema.get('properties',{}))|{'case_id','status','evidence','uncertainty','change_records'}
        final={k:v for k,v in final.items() if k in keep}
    validation=check(final,case,result)
    if not validation['valid']:
        final['status']='partial' if result['blocks'] else 'blocked'
        final['uncertainty'].append({'kind':'schema_violation','errors':validation['errors'],'reason':'Needs contract repair without inventing content'})
        result['characterization']['issues']=copy.deepcopy(final['uncertainty'])
    result['status']=final['status'];result['uncertainty']=copy.deepcopy(final['uncertainty'])
    write_json(output/'parsed.json',result)
    write_json(output/'result.json',final)
    write_json(output/'characterization.json',result['characterization'])
    write_json(output/'execution/results/quality.json',result['quality'])
    write_json(output/'execution/results/schema_validation.json',validation)
    write_json(output/'execution/results/reading_order.json',{'block_ids':result['reading_order'],'pages':result['characterization']['documents'],
                   'continuations':[{'block_id':b['block_id'],'continue_of':b['continue_of']} for b in result['blocks'] if b.get('continue_of')]})
    for name in ('result.json','parsed.json','characterization.json','execution/results/quality.json','execution/results/schema_validation.json'):
        recorder.artifact(name)
    recorder.event('observation','Finished parsing with status '+final['status'],body=f"blocks={len(result['blocks'])}; tables={len(result['tables'])}; schema_valid={validation['valid']}")
    recorder.manifest(result['characterization'],0 if validation['valid'] else 2)
    (output/'README.md').write_text('Actual runtime outputs\n\nresult.json follows the case contract. parsed.json retains full extraction. '
        'Physical pages are 1-based; bboxes are top-left PDF points. Inspect execution/results/quality.json for samples and limits. '
        'Trace records are program events, not fabricated model requests.\n',encoding='utf-8')
    print(json.dumps({'status':final['status'],'result':str(output/'result.json'),'blocks':len(result['blocks']),
                      'schema_valid':validation['valid'],'unresolved_contract_fields':unknown},ensure_ascii=False))
    return 0 if validation['valid'] else 2


if __name__=='__main__':raise SystemExit(main())
