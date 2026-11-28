"""Validate result against its original input contract and anchor invariants."""
import argparse
import json
import math
from pathlib import Path
from contracts import contract_schema, validate, write_json


def check(result, case, canonical=None):
    schema, notes = contract_schema(case.get('output_contract'))
    errors = validate(result, schema)
    for key in ('case_id', 'status', 'evidence', 'uncertainty', 'change_records'):
        if key not in result: errors.append(f'{key}: missing required runtime field')
    if result.get('case_id') != case.get('case_id', case.get('id')): errors.append('case_id mismatch')
    source = canonical if canonical is not None else result
    known = {}; dimensions = {}
    for doc in source.get('characterization', {}).get('documents', []):
        for page in doc.get('pages', []):
            dimensions[(doc.get('document_id'),page.get('page'))]=(page.get('width'),page.get('height'))
    def geometry(b, label):
        if type(b.get('page')) is not int or b['page'] < 1: errors.append(f'{label}: invalid physical page')
        box = b.get('bbox')
        if (not isinstance(box, list) or len(box) != 4
                or not all(type(x) in (int, float) and math.isfinite(x) for x in box)):
            errors.append(f'{label}: invalid bbox'); return
        if box[0] >= box[2] or box[1] >= box[3]: errors.append(f'{label}: non-positive bbox area')
        size=dimensions.get((b.get('document_id'),b.get('page')))
        if size and size[0] and size[1] and (box[0]<-1 or box[1]<-1 or box[2]>size[0]+1 or box[3]>size[1]+1):
            errors.append(f'{label}: bbox outside physical page')
    for collection in ('blocks','tables','figures','equations'):
        seen=set()
        for b in source.get(collection, []):
            if not isinstance(b,dict): errors.append(f'{collection}: invalid anchored record'); continue
            identity=b.get('block_id')
            if not isinstance(identity,str) or not identity: errors.append(f'{collection}: missing block_id'); continue
            if identity in seen: errors.append(f'{identity}: duplicate block_id in {collection}')
            seen.add(identity); geometry(b,identity)
            if identity in known and any(known[identity].get(k)!=b.get(k) for k in ('document_id','page','bbox')):
                errors.append(f'{identity}: inconsistent anchor across collections')
            known[identity]=b
    for b in known.values():
        if b.get('continue_of') and b['continue_of'] not in known: errors.append(f"{b['block_id']}: continuation target missing")
    if canonical is not None:
        for collection in ('blocks','tables','figures','equations'):
            seen=set()
            for b in result.get(collection,[]):
                if not isinstance(b,dict): errors.append(f'{collection}: invalid result record');continue
                identity=b.get('block_id');geometry(b,f'result {identity}')
                if identity in seen:errors.append(f'{identity}: duplicate edited result record')
                seen.add(identity)
                if identity not in known:errors.append(f'{identity}: no canonical source anchor')
                elif any(b.get(k)!=known[identity].get(k) for k in ('document_id','page','bbox')):
                    errors.append(f'{identity}: edited result anchor differs from canonical source')
                if b.get('continue_of') and b['continue_of'] not in known:
                    errors.append(f'{identity}: edited continuation target missing')
    for item in result.get('evidence', []):
        if not isinstance(item,dict): errors.append('evidence: expected anchored object');continue
        identity=item.get('block_id'); geometry(item,f'evidence {identity}')
        if identity not in known: errors.append(f'evidence {identity}: nonexistent source block')
        elif any(item.get(k)!=known[identity].get(k) for k in ('document_id','page','bbox')):
            errors.append(f'evidence {identity}: source anchor mismatch')
    return {'valid': not errors, 'errors': errors, 'contract_notes': notes, 'block_count': len(known)}


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('result'); p.add_argument('--case', required=True); p.add_argument('--report'); p.add_argument('--source')
    a = p.parse_args(); result = json.loads(Path(a.result).read_text(encoding='utf-8-sig'))
    source_path=Path(a.source) if a.source else Path(a.result).with_name('parsed.json')
    canonical=json.loads(source_path.read_text(encoding='utf-8-sig')) if source_path.is_file() else None
    case = json.loads(Path(a.case).read_text(encoding='utf-8-sig')); report = check(result, case,canonical)
    if a.report: write_json(a.report, report)
    print(json.dumps(report, ensure_ascii=False)); raise SystemExit(0 if report['valid'] else 2)
