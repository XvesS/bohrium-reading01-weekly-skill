"""Offline evidence graph CLI. Semantic assertions come from an inspecting Agent.

Only the Python standard library is required. No model/API/download is called.
"""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from contracts import contract_schema, field_schema, validate, write_json
from intake import prepare
from validate import validate_graph


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    return json.loads(Path(path).read_text(encoding='utf-8-sig')) if Path(path).is_file() else default


def rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()] if Path(path).is_file() else []


def save_rows(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r, ensure_ascii=False, allow_nan=False) + '\n' for r in data), encoding='utf-8')


def digest(value):
    raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def anchors(record):
    result = []
    for a in [record.get('anchor')] + record.get('anchors', []):
        if a and a not in result:
            result.append(a)
    return result


def stable_id(kind, source, key):
    if not isinstance(key, str) or not key.strip():
        raise ValueError('Every node/edge requires a non-empty local key')
    return kind + '_' + digest([source, key])[:20]


def load_graph(output):
    return {'nodes': rows(output / 'nodes.jsonl'), 'edges': rows(output / 'edges.jsonl')}


def provenance(graph):
    result = []
    for kind in ('node', 'edge'):
        for record in graph[kind + 's']:
            for a in anchors(record):
                result.append({'record_id': 'p_' + digest([record[kind + '_id'], a])[:20],
                               'target_kind': kind, 'target_id': record[kind + '_id'], **a})
    return result


def write_graph(output, graph):
    for name in ('nodes', 'edges'):
        save_rows(output / (name + '.jsonl'), graph[name])
    save_rows(output / 'provenance.jsonl', provenance(graph))


def scaffold(output):
    output.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / 'schema', output / 'schema', dirs_exist_ok=True)
    shutil.copyfile(ROOT / 'validate.py', output / 'validate.py')
    (output / 'docs').mkdir(exist_ok=True)
    shutil.copyfile(ROOT / 'docs/selection.md', output / 'docs/selection.md')


def initialise(args):
    output = Path(args.output).resolve()
    if (output / 'state.json').exists():
        raise ValueError('Output already initialized; use packet/apply/finalize or a fresh directory')
    context = prepare(Path(args.case).resolve(), Path(args.input_dir).resolve(), output,
                      task_path=Path(args.task).resolve() if args.task else None,
                      resources_path=Path(args.resources).resolve() if args.resources else None)
    scaffold(output)
    write_graph(output, {'nodes': [], 'edges': []})
    for name in ('merge_decisions', 'conflicts'):
        save_rows(output / (name + '.jsonl'), [])
    write_json(output / 'id_redirects.json', {})
    write_json(output / 'state.json', {'batches': [], 'reviewed': [], 'uncertainty': [], 'changes': [], 'started_utc': now()})
    write_json(output / 'result.json', {'case_id': context.get('case_id'), 'status': 'blocked' if context['status'] == 'blocked' else 'partial',
               'sources': context['sources'], 'evidence': [], 'uncertainty': context['uncertainty'] + ['Extraction pending; inspect output_contract before finalizing'],
               'change_records': [], 'output_contract': context.get('output_contract'), 'nodes': [], 'edges': []})
    return {'status': context['status'], 'sources': context['sources'], 'paragraphs': len(context['paragraphs']),
            'uncertainty': context['uncertainty'], 'output_contract': context.get('output_contract'),
            'next': 'Read reading_packet.md; apply one evidence-checked primary batch, then secondary batch.'}


def packet(args):
    output = Path(args.output)
    data = rows(output / 'paragraphs.jsonl')
    if args.source:
        data = [r for r in data if r['source_id'] == args.source]
    return {'total': len(data), 'offset': args.offset, 'paragraphs': data[args.offset:args.offset + args.limit]}


def apply_batch(args):
    output = Path(args.output).resolve()
    batch = read(args.batch)
    state = read(output / 'state.json')
    if not state:
        raise ValueError('Run prepare first')
    fingerprint = digest(batch)
    if fingerprint in state['batches']:
        return {'status': 'unchanged', 'batch_sha256': fingerprint}
    source = batch['source_id']
    context = read(output / 'context.json')
    source_table = {s['source_id']: s for s in context['sources']}
    if source not in source_table:
        raise ValueError('Unknown source_id')
    stage = source_table[source].get('stage', batch.get('stage', 'secondary'))
    graph = load_graph(output)
    old_ids = {n['node_id'] for n in graph['nodes']}
    old_edge_ids = {e['edge_id'] for e in graph['edges']}
    old_nodes = copy.deepcopy(graph['nodes'])
    old_edges = copy.deepcopy(graph['edges'])
    redirects = read(output / 'id_redirects.json', {})
    decisions = rows(output / 'merge_decisions.jsonl')
    conflicts = rows(output / 'conflicts.jsonl')
    keymap = {n['node_id']: n['node_id'] for n in graph['nodes']}
    new_nodes = []
    for row in batch.get('nodes', []):
        node = copy.deepcopy(row)
        key = node.pop('key')
        ident = stable_id('n', source, key)
        if ident in old_ids or ident in redirects or key in keymap:
            raise ValueError('Duplicate node key; use existing id to reference accepted nodes: ' + key)
        node.update(node_id=ident, source_id=source, added_in=stage)
        node.setdefault('attribution', 'self')
        if not anchors(node) or any(a['source_id'] != source for a in anchors(node)):
            raise ValueError('New node evidence must belong to batch source')
        keymap[key] = ident
        keymap[ident] = ident
        new_nodes.append(node)
    graph['nodes'].extend(new_nodes)
    node_table = {n['node_id']: n for n in graph['nodes']}

    def resolve(value):
        ident = keymap.get(value, value)
        seen = set()
        while ident in redirects:
            if ident in seen:
                raise ValueError('Cyclic redirect')
            seen.add(ident)
            ident = redirects[ident]
        if ident not in node_table:
            raise ValueError('Unknown node reference: ' + str(value))
        return ident

    for row in batch.get('edges', []):
        edge = copy.deepcopy(row)
        ident = stable_id('e', source, edge.pop('key'))
        if ident in old_edge_ids or any(e['edge_id'] == ident for e in graph['edges']):
            raise ValueError('Duplicate edge key')
        edge.update(edge_id=ident, subject=resolve(edge['subject']), object=resolve(edge['object']), added_in=stage)
        edge.setdefault('direction', 'subject_to_object')
        edge.setdefault('qualifiers', {'conditions': 'not_reported'})
        if not anchors(edge) or any(a['source_id'] != source for a in anchors(edge)):
            raise ValueError('New edge evidence must belong to batch source; compare papers in queries, not fused claims')
        graph['edges'].append(edge)

    for row in batch.get('alignments', []):
        a_id, b_id = resolve(row['candidate_a']), resolve(row['candidate_b'])
        if a_id == b_id:
            raise ValueError('Alignment requires two different nodes')
        a, b = node_table[a_id], node_table[b_id]
        decision = {**copy.deepcopy(row), 'candidate_a': a_id, 'candidate_b': b_id,
                    'candidate_snapshots': [copy.deepcopy(a), copy.deepcopy(b)],
                    'decision_id': 'm_' + digest([a_id, b_id, row['decision']])[:20]}
        if not row.get('basis') or not row.get('evidence'):
            raise ValueError('Alignment needs basis and exact source anchors for both candidates')
        if row['decision'] == 'merge':
            if a['layer'] != 'concept' or b['layer'] != 'concept' or a['type'] != b['type']:
                raise ValueError('Merge is restricted to concepts of the same type')
            if row.get('criterion') not in ('exact_identity', 'explicit_alias'):
                raise ValueError('Merge requires criterion exact_identity or explicit_alias; lexical similarity is insufficient')
            if not row.get('identity_explanation'):
                raise ValueError('Explain shared meaning and checked condition/metric differences')
            # Preserve already accepted node IDs. In particular never erase baseline IDs.
            if a_id not in old_ids and b_id in old_ids:
                a, b, a_id, b_id = b, a, b_id, a_id
            if b_id in old_ids:
                raise ValueError('Cannot retire an already accepted ID; align a new candidate into an existing concept')
            if a['type'] == 'Metric' and a.get('definition') != b.get('definition'):
                raise ValueError('Metrics with differing or unreported definitions cannot be merged')
            if a['type'] == 'Metric' and a.get('definition') in (None, 'not_reported'):
                raise ValueError('Metric merge needs an explicit comparable definition')
            a['anchors'] = anchors(a) + [x for x in anchors(b) if x not in anchors(a)]
            a.setdefault('aliases', []).append({'surface': b['surface'], 'anchor': b['anchor']})
            a['aliases'].extend(x for x in b.get('aliases', []) if x not in a['aliases'])
            a['source_ids'] = sorted({x['source_id'] for x in anchors(a)})
            redirects[b_id] = a_id
            graph['nodes'] = [n for n in graph['nodes'] if n['node_id'] != b_id]
            decision['survivor_id'] = a_id
            for edge in graph['edges']:
                for field in ('subject', 'object'):
                    if edge[field] == b_id:
                        edge[field] = a_id
        elif row['decision'] in ('keep_separate', 'unresolved'):
            if row['decision'] == 'unresolved':
                if not row.get('needed_evidence'):
                    raise ValueError('Unresolved alignment needs needed_evidence')
                a.setdefault('possibly_same_as', []).append(b_id)
                b.setdefault('possibly_same_as', []).append(a_id)
            conflicts.append({'conflict_id': 'c_' + decision['decision_id'][2:], 'kind': row.get('conflict_kind', 'identity_uncertain' if row['decision'] == 'unresolved' else 'distinct_objects'),
                              'node_ids': [a_id, b_id], 'status': 'unresolved' if row['decision'] == 'unresolved' else 'preserved',
                              'reason': row['basis'], 'evidence': row['evidence']})
        else:
            raise ValueError('Unknown alignment decision')
        decisions.append(decision)
    for row in batch.get('conflicts', []):
        if not row.get('reason') or not row.get('evidence'):
            raise ValueError('Conflicts require reason and source evidence')
        conflict = copy.deepcopy(row)
        conflict['node_ids'] = [resolve(n) for n in conflict.get('node_ids', [])]
        conflict.setdefault('conflict_id', 'c_' + digest(conflict)[:20])
        conflicts.append(conflict)
    paragraph_ids = {(p['source_id'], p['paragraph_id']) for p in context['paragraphs']}
    for pid in batch.get('reviewed_paragraphs', []):
        if (source, pid) not in paragraph_ids:
            raise ValueError('Unknown reviewed paragraph: ' + str(pid))
        pair = [source, pid]
        if pair not in state['reviewed']:
            state['reviewed'].append(pair)
    state['uncertainty'].extend(batch.get('uncertainty', []))
    change = {'stage': stage, 'source_id': source, 'batch_sha256': fingerprint,
              'added_nodes': len({n['node_id'] for n in graph['nodes']} - old_ids), 'candidate_nodes': len(new_nodes),
              'added_edges': len(graph['edges']) - len(old_edges),
              'merged_groups': sum(d['decision'] == 'merge' for d in batch.get('alignments', [])),
              'kept_separate': sum(d['decision'] == 'keep_separate' for d in batch.get('alignments', [])),
              'unresolved': sum(d['decision'] == 'unresolved' for d in batch.get('alignments', [])),
              'added_conflicts': len(conflicts) - len(rows(output / 'conflicts.jsonl')), 'timestamp': now()}
    state['changes'].append(change)
    state['batches'].append(fingerprint)
    # Stage everything and validate before replacing any accepted graph file.
    with tempfile.TemporaryDirectory(prefix='kg-transaction-') as temporary:
        staged = Path(temporary)
        for name in ('sources.json', 'paragraphs.jsonl'):
            shutil.copyfile(output / name, staged / name)
        shutil.copytree(output / 'schema', staged / 'schema')
        write_graph(staged, graph)
        save_rows(staged / 'merge_decisions.jsonl', decisions)
        save_rows(staged / 'conflicts.jsonl', conflicts)
        write_json(staged / 'id_redirects.json', redirects)
        result = validate_graph(staged, final=False)
        if not result['valid']:
            write_json(output / 'last_rejected_batch.json', {'batch_sha256': fingerprint, 'validation': result})
            raise ValueError('Batch rejected without changing accepted graph: ' + json.dumps(result['errors'], ensure_ascii=False))
        if stage != 'primary' and not (output / 'baseline/graph.json').exists():
            write_json(output / 'baseline/graph.json', {'nodes': old_nodes, 'edges': old_edges})
            save_rows(output / 'baseline/nodes.jsonl', old_nodes)
            save_rows(output / 'baseline/edges.jsonl', old_edges)
            write_json(output / 'baseline/metadata.json', {'saved_utc': now(), 'before_batch': fingerprint, 'node_ids': sorted(old_ids), 'edge_ids': sorted(old_edge_ids)})
        for name in ('nodes.jsonl', 'edges.jsonl', 'provenance.jsonl', 'merge_decisions.jsonl', 'conflicts.jsonl', 'id_redirects.json'):
            shutil.copyfile(staged / name, output / name)
    write_json(output / 'state.json', state)
    export_graph(output)
    # Honest checkpoint after every accepted batch, even if final serialization is not ready.
    write_json(output / 'result.json', {'case_id': context['case_id'], 'status': 'partial', **graph,
               'sources': context['sources'], 'evidence': provenance(graph),
               'uncertainty': context['uncertainty'] + state['uncertainty'] + ['Final contract mapping and query verification pending'],
               'change_records': state['changes']})
    return {'status': 'accepted', 'change': change, 'key_to_id': {k: redirects.get(v, v) for k, v in keymap.items() if not k.startswith('n_')}}


def export_graph(output):
    graph = load_graph(output)
    graph['directed'] = True
    graph['note'] = 'Concept identity does not imply shared instances. Dashed edges carry no direct evidence.'
    write_json(output / 'graph/graph.json', graph)
    ns = 'http://graphml.graphdrawing.org/xmlns'
    ET.register_namespace('', ns)
    root = ET.Element('{%s}graphml' % ns)
    for key in ('label', 'type', 'layer', 'properties'):
        ET.SubElement(root, '{%s}key' % ns, {'id': key, 'for': 'all', 'attr.name': key, 'attr.type': 'string'})
    g = ET.SubElement(root, '{%s}graph' % ns, {'id': 'evidence-graph', 'edgedefault': 'directed'})
    for n in graph['nodes']:
        node = ET.SubElement(g, '{%s}node' % ns, {'id': n['node_id']})
        for key, value in [('label', n['surface']), ('type', n['type']), ('layer', n['layer']), ('properties', json.dumps(n, ensure_ascii=False))]:
            ET.SubElement(node, '{%s}data' % ns, {'key': key}).text = value
    for e in graph['edges']:
        edge = ET.SubElement(g, '{%s}edge' % ns, {'id': e['edge_id'], 'source': e['subject'], 'target': e['object']})
        ET.SubElement(edge, '{%s}data' % ns, {'key': 'label'}).text = e['relation']
        ET.SubElement(edge, '{%s}data' % ns, {'key': 'properties'}).text = json.dumps(e, ensure_ascii=False)
    ET.ElementTree(root).write(output / 'graph/graph.graphml', encoding='utf-8', xml_declaration=True)
    # Self-contained browser inspector; no CDN, network requests, eval or HTML injection.
    data = json.dumps(graph, ensure_ascii=False).replace('<', '\\u003c').replace('&', '\\u0026')
    template = (ROOT / 'scripts/preview.html').read_text(encoding='utf-8')
    (output / 'graph/preview.html').write_text(template.replace('__GRAPH_DATA__', data), encoding='utf-8')


def candidate_pairs(args):
    import re
    graph = load_graph(Path(args.output))
    def normal(s):
        return re.sub(r'\s+', ' ', s.strip()).casefold()
    candidates = []
    for i, a in enumerate(graph['nodes']):
        for b in graph['nodes'][i + 1:]:
            if a.get('source_id') == b.get('source_id'):
                continue
            if normal(a['surface']) == normal(b['surface']):
                candidates.append({'candidate_a': a['node_id'], 'candidate_b': b['node_id'],
                    'surface': a['surface'], 'suggestion': 'keep_separate' if 'instance' in (a['layer'], b['layer']) else 'review_meaning',
                    'reason': 'Lexical match is a candidate only; chemical case, acronym meanings and metric definitions must be checked',
                    'evidence': anchors(a) + anchors(b)})
    return {'candidate_pairs': candidates, 'automatic_merges': 0}


def run_query(output, spec):
    graph = load_graph(output)
    nodes = {n['node_id']: n for n in graph['nodes']}
    edges = graph['edges']
    mode = spec['mode']
    selected_nodes, selected_edges = [], []
    answer, missing = None, []
    status = 'answered'
    if mode == 'compare':
        wanted = spec.get('types', ['Method', 'Material', 'Condition', 'Dataset', 'Metric'])
        selected_nodes = [n for n in graph['nodes'] if n['type'] in wanted]
        ids = {n['node_id'] for n in selected_nodes}
        selected_edges = [e for e in edges if e['subject'] in ids or e['object'] in ids]
        by_source = {}
        for source in read(output / 'sources.json', {}).get('sources', []):
            sid = source['source_id']
            by_source[sid] = {'nodes': [n['node_id'] for n in selected_nodes if sid in {a['source_id'] for a in anchors(n)}],
                             'relations': [{'edge_id': e['edge_id'], 'subject': e['subject'], 'relation': e['relation'], 'object': e['object'],
                                            'qualifiers': e['qualifiers'], 'evidence_strength': e['evidence_strength'], 'attribution': e['attribution']}
                                           for e in selected_edges if sid in {a['source_id'] for a in anchors(e)}]}
        answer = by_source
        if not selected_nodes:
            status, missing = 'undetermined', ['No extracted objects matching query types; absence of extraction is not scientific absence']
    elif mode == 'trace':
        target = spec.get('target_id')
        selected_edges = [e for e in edges if e['edge_id'] == target or target in (e['subject'], e['object'])]
        selected_nodes = [n for n in graph['nodes'] if n['node_id'] == target]
        answer = {'target_id': target, 'claims': [{'edge_id': e['edge_id'], 'claim_text': e['claim_text'], 'attribution': e['attribution'],
                                                'evidence_strength': e['evidence_strength'], 'qualifiers': e['qualifiers']} for e in selected_edges]}
        if not selected_nodes and not selected_edges:
            status, missing = 'undetermined', ['Target ID is absent from the accepted graph']
    elif mode == 'relation':
        sub, obj, rel = spec.get('subject'), spec.get('object'), spec.get('relation')
        selected_nodes = [nodes[x] for x in (sub, obj) if x in nodes]
        matching = [e for e in edges if e['subject'] == sub and e['object'] == obj and e['relation'] == rel]
        selected_edges = matching or [e for e in edges if {e['subject'], e['object']} == {sub, obj}]
        requested = spec.get('qualifiers', {})
        direct = [e for e in matching if e['evidence_strength'] == 'direct' and e['attribution'] == 'self'
                  and all(e['qualifiers'].get(k) == v for k, v in requested.items())]
        answer = {'requested_relation': {'subject': sub, 'relation': rel, 'object': obj, 'qualifiers': requested},
                  'direct_edges': [e['edge_id'] for e in direct], 'candidate_edges': [e['edge_id'] for e in selected_edges]}
        if not direct:
            status = 'undetermined'
            missing = ['No direct author-attributed statement establishes this directed relation under the requested qualifiers.',
                       'Need a paragraph that states the relation and identifies both objects and applicable conditions; co-occurrence, cited work, inference or missing extraction cannot establish it.']
        elif any(set(c.get('node_ids', [])) & {sub, obj} and c.get('kind') == 'conclusion_conflict' for c in rows(output / 'conflicts.jsonl')):
            status, missing = 'conflict', ['Conflicting source claims are preserved; inspect conflict evidence and conditions.']
    else:
        raise ValueError('Unknown query mode')
    ids = {n['node_id'] for n in selected_nodes} | {e[k] for e in selected_edges for k in ('subject', 'object')}
    selected_nodes = [nodes[x] for x in sorted(ids) if x in nodes]
    evidence = provenance({'nodes': selected_nodes, 'edges': selected_edges})
    return {'query': spec, 'status': status, 'answer': answer, 'missing_evidence': missing,
            'subgraph': {'node_ids': sorted(ids), 'edge_ids': [e['edge_id'] for e in selected_edges]}, 'evidence': evidence}


def query(args):
    output = Path(args.output).resolve()
    spec = read(args.spec)
    qid = spec['query_id']
    if not qid or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in qid):
        raise ValueError('query_id must be a safe directory name')
    dest = output / 'queries' / qid
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / 'spec.json', spec)
    command = [sys.executable, '-B', str(Path(__file__).resolve()), 'query-worker', '--output', str(output), '--spec', str(dest / 'spec.json')]
    started = now()
    process = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=30)
    finished = now()
    (dest / 'stdout.txt').write_text(process.stdout, encoding='utf-8', newline='\n')
    log = {'command': command, 'started_utc': started, 'finished_utc': finished, 'exit_code': process.returncode,
           'graph_sha256': digest(load_graph(output)), 'stdout_sha256': digest(process.stdout.encode('utf-8')), 'stderr': process.stderr}
    write_json(dest / 'run.log', log)
    (dest / 'query.md').write_text('# ' + spec.get('question', qid) + '\n\n```sh\n' + subprocess.list2cmdline(command) + '\n```\n\nExecutable specification: `spec.json`. Results are bounded by the extracted graph.\n', encoding='utf-8')
    if process.returncode:
        raise ValueError('Query subprocess failed: ' + process.stderr)
    result = json.loads(process.stdout)
    write_json(dest / 'result.json', result)
    text = ['# Query evidence', '', 'Status: ' + result['status'], '', *result['missing_evidence'], '', '| Target | Source | Paragraph | Exact quote |', '|---|---|---|---|']
    for p in result['evidence']:
        text.append('| ' + ' | '.join(str(p[k]).replace('|', '\\|').replace('\n', ' ') for k in ('target_id', 'source_id', 'paragraph_id', 'quote')) + ' |')
    (dest / 'evidence.md').write_text('\n'.join(text) + '\n', encoding='utf-8')
    return result


def finalise(args):
    output = Path(args.output).resolve()
    context, state = read(output / 'context.json'), read(output / 'state.json')
    graph = load_graph(output)
    export_graph(output)
    checks = validate_graph(output, final=True)
    write_json(output / 'validation.json', checks)
    all_p = {(p['source_id'], p['paragraph_id']) for p in context['paragraphs']}
    reviewed = {tuple(p) for p in state['reviewed']}
    queries = [read(p) for p in sorted((output / 'queries').glob('*/result.json'))]
    uncertainty = list(context['uncertainty']) + state['uncertainty']
    required_sources = {s['source_id'] for s in context['sources']}
    node_sources = {a['source_id'] for n in graph['nodes'] for a in anchors(n)}
    edge_sources = {a['source_id'] for e in graph['edges'] for a in anchors(e)}
    uncovered_sources = required_sources - (node_sources & edge_sources)
    if uncovered_sources:
        uncertainty.append('Sources missing substantive nodes or relations: ' + ', '.join(sorted(uncovered_sources)))
    if all_p - reviewed:
        uncertainty.append(f'{len(all_p - reviewed)}/{len(all_p)} paragraphs not declared reviewed; graph is incomplete')
    if not graph['nodes'] or not graph['edges']:
        uncertainty.append('No usable nodes or relations extracted')
    for q in queries:
        if q['status'] in ('undetermined', 'conflict'):
            uncertainty.append({'query_id': q['query']['query_id'], 'status': q['status'], 'reason': q['missing_evidence']})
    counts = {'nodes': len(graph['nodes']), 'edges': len(graph['edges']), 'sources': len(context['sources']),
              'reviewed_paragraphs': len(reviewed), 'total_paragraphs': len(all_p),
              'paragraph_review_rate': len(reviewed) / len(all_p) if all_p else 0,
              'merges': sum(d['decision'] == 'merge' for d in rows(output / 'merge_decisions.jsonl')),
              'kept_separate': sum(d['decision'] == 'keep_separate' for d in rows(output / 'merge_decisions.jsonl')),
              'unresolved': sum(d['decision'] == 'unresolved' for d in rows(output / 'merge_decisions.jsonl')),
              'conflicts': len(rows(output / 'conflicts.jsonl')), 'queries_executed': len(queries),
              'queries_answered': sum(q['status'] == 'answered' for q in queries), **checks.get('metrics', {})}
    # Undetermined scientific questions alone are not execution failure.
    completed = (context['status'] == 'success' and not state['uncertainty'] and reviewed == all_p and bool(all_p)
                 and bool(graph['nodes']) and bool(graph['edges']) and not uncovered_sources and checks['valid'])
    status = 'success' if completed else ('blocked' if context['status'] == 'blocked' else 'partial')
    result = {'case_id': context['case_id'], 'status': status, **graph, 'sources': context['sources'],
              'evidence': provenance(graph), 'uncertainty': uncertainty, 'change_records': state['changes'],
              'merge_decisions': rows(output / 'merge_decisions.jsonl'), 'conflicts': rows(output / 'conflicts.jsonl'),
              'queries': queries, 'statistics': counts,
              'artifacts': {'graph': 'graph/graph.json', 'graphml': 'graph/graph.graphml', 'preview': 'graph/preview.html', 'validation': 'validation.json'}}
    write_json(output / 'result.canonical.json', result)
    schema, issues = contract_schema(context.get('output_contract'))
    if args.answer:
        # Agent supplies exact contract shape from runtime input. Canonical status/evidence
        # remain available as separate audited artifacts; status may not be inflated.
        mapped = read(args.answer)
        if mapped.get('case_id') != context['case_id'] or mapped.get('status') != status:
            raise ValueError('Contract answer must retain canonical case_id and honest status: ' + status)
        for key in ('evidence', 'uncertainty', 'change_records'):
            if key not in mapped:
                raise ValueError('Contract answer missing ' + key)
        result = mapped
    else:
        fields = field_schema(schema)
        properties = fields.get('properties', {})
        aliases = {'entities': graph['nodes'], 'relations': graph['edges'], 'graph': graph, 'knowledge_graph': graph,
                   'query_results': queries, 'alignment_decisions': result['merge_decisions']}
        if properties:
            if fields.get('additionalProperties') is False:
                result = {k: v for k, v in result.items() if k in properties}
            for key in properties:
                if key not in result and key in aliases:
                    result[key] = aliases[key]
                elif key not in result and key in fields.get('required', []):
                    issues.append('Unmapped contract field ' + key + '; provide --answer with actual supported content')
    errors = validate(result, schema) + issues
    if errors:
        result['status'] = 'partial' if status != 'blocked' else 'blocked'
        result.setdefault('uncertainty', []).extend(errors)
    write_json(output / 'result.json', result)
    write_json(output / 'contract_validation.json', {'valid': not errors, 'errors': errors, 'output_contract': context.get('output_contract')})
    lines = ['# Evidence graph report', '', '| Measurement | Observed |', '|---|---|']
    lines += [f'| {k} | {v} |' for k, v in counts.items()]
    lines += ['', 'Status: ' + result.get('status', 'partial'), '',
              'Structural validator: ' + ('PASS' if checks['valid'] else 'FAIL'),
              'Contract validation: ' + ('PASS' if not errors else 'FAIL'), '',
              'These are structural/coverage measurements, not semantic accuracy or official benchmark scores.',
              'Review rate is Agent-declared reading coverage, not entity recall. A true undetermined answer is not a failed execution.', '',
              '## Incremental stages', '', json.dumps(state['changes'], ensure_ascii=False, indent=2), '',
              'Accepted primary nodes/edges are persisted before secondary input is applied. Baseline is in baseline/.',
              'Replay prepare, apply primary batch, apply secondary batch, query for each spec, then finalize.', '',
              '## Limits and uncertainty', '', *[json.dumps(u, ensure_ascii=False) if not isinstance(u, str) else u for u in uncertainty + errors + checks['errors']], '',
              'Inline formulas and superscripts/subscripts are preserved exactly as supplied. For source checking use the supplied secondary-publisher.xml; no PDF pages are invented.',
              'Nodes and edge evidence refer to organizer paragraph IDs. Duplicate formats do not add independent evidence.',
              'No automatic claim-completeness, contradiction-discovery or scientific-direction accuracy is asserted. Audit the source quotes.', '',
              '## Query executions', '']
    lines += [f"- {q['query']['query_id']}: {q['status']} — queries/{q['query']['query_id']}/run.log" for q in queries]
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {'status': result.get('status'), 'valid': checks['valid'] and not errors, 'counts': counts,
            'errors': checks['errors'] + errors, 'output': str(output)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'packet', 'apply', 'candidates', 'query', 'query-worker', 'finalize', 'validate'):
        p = sub.add_parser(name)
        p.add_argument('--output', default='/app/output')
        if name == 'prepare':
            p.add_argument('--case', default='/input/case.json'); p.add_argument('--input-dir', default='/input')
            p.add_argument('--task'); p.add_argument('--resources')
        if name == 'packet':
            p.add_argument('--source'); p.add_argument('--offset', type=int, default=0); p.add_argument('--limit', type=int, default=20)
        if name == 'apply': p.add_argument('--batch', required=True)
        if name in ('query', 'query-worker'): p.add_argument('--spec', required=True)
        if name == 'finalize': p.add_argument('--answer')
    args = parser.parse_args()
    functions = {'prepare': initialise, 'packet': packet, 'apply': apply_batch, 'candidates': candidate_pairs,
                 'query': query, 'query-worker': lambda a: run_query(Path(a.output), read(a.spec)),
                 'finalize': finalise, 'validate': lambda a: validate_graph(Path(a.output), final=True)}
    try:
        result = functions[args.command](args)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result.get('valid', True) else 2
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'partial', 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
