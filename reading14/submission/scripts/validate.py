"""Validate portable exports, evidence, IDs, links, metrics and supplied contract."""
import argparse
import json
from pathlib import Path
from contracts import project, write_json
from core import digest, dumps, check_evidence, provenance_identity, CATEGORIES
from serialize import dataset, jsonld, parse_trig


def read(path): return json.loads(path.read_text(encoding='utf-8'))
def rows(path): return [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines() if x.strip()]


def validate_output(root,strict=False):
    root=Path(root); errors=[]
    try:
        result=read(root/'result.json'); canon=read(root/'canonical.json'); contract=read(root/'contract.json')
        assertions=rows(root/'assertions.jsonl'); evidence=rows(root/'evidence.jsonl'); pub=read(root/'pubinfo.json'); qc=read(root/'qc.json')
        paras=rows(root/'source_paragraphs.jsonl'); cv=read(root/'cv/relations.json')
        projected,projection_errors=project(canon,contract,read(root/'mapping.json'))
        errors.extend(projection_errors)
        if result!=projected: errors.append('result.json differs from the reproducible contract projection')
        if canon.get('status') not in ('success','partial','blocked'): errors.append('Invalid status')
        for key in ('uncertainty','change_records'):
            if not isinstance(canon.get(key),list): errors.append(key+' must be array')
        if assertions!=canon['assertions'] or evidence!=canon['evidence'] or pub!=canon['publication_info'] or qc!=canon['qc']:
            errors.append('Sidecars differ from canonical result')
        aids={a['assert_id'] for a in assertions}; eids={e['evidence_id'] for e in evidence}
        if len(aids)!=len(assertions) or len(eids)!=len(evidence): errors.append('Duplicate identifiers')
        emap={e['evidence_id']:e for e in evidence}; pmap={(p['source_id'],p['para_id']):p for p in paras}
        sources={s['source_id']:s for s in pub['sources']}; qmap={q['assert_id']:q for q in qc['items']}
        if set(qmap)!=aids: errors.append('QC assertion references differ')
        for a in assertions:
            aid=a['assert_id']; evs=[emap[eid] for eid in a['evidence_ids']]
            if aid!=a['np_uri']+'#a1': errors.append('Assertion ID format: '+aid)
            factual={k:a[k] for k in ('subject','predicate','object','qualifiers','assertion_type')}
            identity=[]
            for ev_index,ev in enumerate(evs,1):
                s=sources.get(ev['source_id'],{})
                identity.append(provenance_identity(ev,s))
                if ev['evidence_id']!=a['np_uri']+'#ev'+str(ev_index): errors.append('Evidence identifier format mismatch')
                checked,issues=check_evidence(a,ev,pmap,sources,cv)
                if checked['span_check']!=ev['span_check']: errors.append('Unreproducible span_check: '+ev['evidence_id'])
                reported={i['category'] for i in qmap[aid]['issues']}
                if any(i['category'] not in reported for i in issues): errors.append('Unreported evidence QC category: '+aid)
            expected='urn:np:sha256:'+digest({'assertion':factual,'provenance':identity})
            if a['np_uri']!=expected: errors.append('Content hash mismatch: '+aid)
            if a['predicate']['polarity'] not in ('positive','negative','uncertain'): errors.append('Invalid polarity: '+aid)
            if a['predicate']['relation'] not in cv['relations'] and not any(i['category']=='relation_error' for i in qmap[aid]['issues']): errors.append('Unflagged relation outside CV')
            if a['assertion_type'] not in ('direct_evidence','inferred','not_assertable'): errors.append('Invalid assertion_type')
            if not isinstance(a['qualifiers'],dict): errors.append('qualifiers must be object')
            if a['confidence'].get('level') not in ('high','medium','low') or not a['confidence'].get('basis'): errors.append('Invalid confidence basis')
            for link in a['links']:
                if link['target'] not in aids: errors.append('Dangling claim link')
            if qmap[aid]['passed']!= (not qmap[aid]['issues']): errors.append('QC passed flag wrong')
        for e in evidence:
            if e['assert_id'] not in aids: errors.append('Dangling evidence assert_id')
            if e['evidence_id'] not in next(a['evidence_ids'] for a in assertions if a['assert_id']==e['assert_id']): errors.append('Reverse evidence link missing')
            if e['source_id'] not in sources: errors.append('Evidence source missing')
        m=qc['metrics']; n=len(assertions); passed=sum(x['passed'] for x in qc['items'])
        expected_counts={cat:sum(any(i['category']==cat for i in q['issues']) for q in qc['items']) for cat in CATEGORIES}
        expected={'assertion_count':n,'passed':passed,'pass_rate':passed/n if n else None,'counts':expected_counts,
                  'evidence_binding_rate':sum(bool(a['evidence_ids']) for a in assertions)/n if n else None,
                  'verbatim_rate':sum(e['span_check']['verbatim'] for e in evidence)/len(evidence) if evidence else None,
                  'role_coverage_rate':sum(len(e['span_check']['roles_covered'])==3 for e in evidence)/len(evidence) if evidence else None}
        for k,v in expected.items():
            if m.get(k)!=v: errors.append('Incorrect metric: '+k)
        if canon['status']=='success' and (canon['uncertainty'] or passed!=n or not n): errors.append('Success contradicts unresolved issues')
        graphs=dataset(canon)
        if jsonld(graphs)!=read(root/'np/nanopublications.jsonld'): errors.append('JSON-LD differs from canonical graph')
        parsed=parse_trig((root/'np/nanopublications.trig').read_text(encoding='utf-8'))
        normalize=lambda gs:{g:sorted(dumps(t) for t in triples) for g,triples in gs.items()}
        if normalize(parsed)!=normalize(graphs): errors.append('TriG graph round-trip mismatch')
        if strict and (canon['status']!='success' or passed!=n or n<20 or m['verbatim_rate']!=1): errors.append('Strict quality gate failed; see qc_report.md/report.md')
    except (KeyError,TypeError,ValueError,OSError,StopIteration) as exc:
        errors.append(type(exc).__name__+': '+str(exc))
    return {'valid':not errors,'errors':errors,'strict':strict,'scope':'Structure, contract, evidence mechanics, recomputed metrics and RDF; not independent scientific truth verification'}


def main():
    p=argparse.ArgumentParser(); p.add_argument('--output',default='.'); p.add_argument('--strict',action='store_true'); a=p.parse_args()
    report=validate_output(a.output,a.strict); write_json(Path(a.output)/'validation.json',report)
    print(json.dumps(report,ensure_ascii=False)); raise SystemExit(0 if report['valid'] else 1)


if __name__=='__main__': main()
