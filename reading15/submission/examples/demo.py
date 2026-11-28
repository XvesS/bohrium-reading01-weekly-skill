"""Create and execute an explicitly synthetic example, never a formal answer."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def build(work):
    source = work / 'input'
    source.mkdir(parents=True, exist_ok=True)
    texts = {
        'synthetic-primary': [
            'We used pulse sampling (PS) on sample Q at 20 C.',
            'For pulse sampling, mean absolute error (MAE) on set A was 2 units; the sample Q material was copper.',
            'AP was used for preprocessing; its expansion was not reported.',
            'We discussed pulse fitting and pulse sampling together but made no performance comparison.'
        ],
        'synthetic-secondary': [
            'We used pulse sampling (PS) on sample Q at 40 C.',
            'For pulse sampling, mean absolute error (MAE) on set B was normalized to the range; the sample Q material was copper.',
            'AP was used for preprocessing; its expansion was not reported.',
            'Rao reported that pulse fitting outperforms pulse sampling; we did not test that claim.'
        ]}
    papers = []
    for i, (sid, paragraphs) in enumerate(texts.items()):
        filename = ('primary' if i == 0 else 'secondary') + '-material.json'
        paper = {'source_id': sid, 'doi': 'not_reported', 'title': 'Synthetic example ' + str(i + 1),
                 'authors': ['Example author ' + str(i + 1)], 'license': 'CC0-1.0 (author-created synthetic text)',
                 'paragraphs': [{'paragraph_id': ('a' if i == 0 else 'b') + str(j + 1), 'text': text, 'section': 'Synthetic methods/results'} for j, text in enumerate(paragraphs)]}
        write(source / filename, paper)
        papers.append({**{k: v for k, v in paper.items() if k != 'paragraphs'}, 'file': filename,
                       'sha256': hashlib.sha256((source / filename).read_bytes()).hexdigest()})
    write(source / 'corpus-manifest.json', {'sources': papers})
    write(source / 'material.json', {'description': 'Combined index, not an independent paper', 'paragraphs': [
        {'source_id': sid, 'paragraph_id': ('a' if i == 0 else 'b') + str(j + 1), 'text': text}
        for i, (sid, paragraphs) in enumerate(texts.items()) for j, text in enumerate(paragraphs)]})
    required = ['case_id', 'status', 'nodes', 'edges', 'evidence', 'uncertainty', 'change_records']
    write(source / 'case.json', {'case_id': 'author-synthetic-alignment', 'materials': [p['file'] for p in papers],
        'output_contract': {'type': 'object', 'required': required, 'properties': {
            k: {'type': 'string' if k in ('case_id', 'status') else 'array'} for k in required}}})
    (source / 'task.md').write_text('Build a graph for the two synthetic papers. Keep physical samples separate. Execute compare, trace and uncertain relation queries. This is an author example, not official input.\n', encoding='utf-8')
    (source / 'resources.yaml').write_text('runtime: python-standard-library\nnetwork: disabled-by-python-audit-hook\n', encoding='utf-8')
    return source, texts


def make_batch(sid, texts, ids=None):
    secondary = sid.endswith('secondary')
    prefix = 'b' if secondary else 'a'
    def anchor(i):
        return {'source_id': sid, 'paragraph_id': prefix + str(i), 'quote': texts[sid][i - 1]}
    def node(key, surface, typ, layer, i, **extra):
        return {'key': key, 'surface': surface, 'type': typ, 'layer': layer, 'attribution': 'self', 'anchor': anchor(i), **extra}
    nodes = [node('method', 'pulse sampling', 'Method', 'concept', 1),
             node('run', 'pulse sampling', 'Method', 'instance', 1),
             node('sample', 'sample Q', 'Material', 'instance', 1),
             node('copper', 'copper', 'Material', 'concept', 2),
             node('metric', 'mean absolute error (MAE)', 'Metric', 'concept', 2, definition='range normalized' if secondary else 'absolute units'),
             node('dataset', 'set B' if secondary else 'set A', 'Dataset', 'instance', 2),
             node('condition', '40 C' if secondary else '20 C', 'Condition', 'instance', 1),
             node('ambiguous', 'AP', 'Method', 'concept', 3),
             node('alternative', 'pulse fitting', 'Method', 'concept', 4, **({'attribution': 'cited'} if secondary else {})),
             node('finding', texts[sid][1], 'Finding', 'instance', 2)]
    def edge(key, sub, rel, obj, i, strength='direct', attribution='self', **qualifiers):
        return {'key': key, 'subject': sub, 'relation': rel, 'object': obj,
                'direction': 'subject_to_object', 'evidence_strength': strength, 'attribution': attribution,
                'qualifiers': qualifiers or {'conditions': 'not_reported'}, 'anchor': anchor(i), 'claim_text': texts[sid][i - 1]}
    edges = [edge('instance', 'run', 'instance_of', 'method', 1),
             edge('uses', 'run', 'uses', 'sample', 1, temperature='40 C' if secondary else '20 C'),
             edge('conditions', 'run', 'uses', 'condition', 1),
             edge('metric', 'run', 'measured_by', 'metric', 2, definition='range normalized' if secondary else 'absolute units'),
             edge('dataset', 'run', 'evaluated_on', 'dataset', 2),
             edge('finding', 'run', 'produces', 'finding', 2)]
    if secondary:
        edges.append(edge('cited-comparison', 'alternative', 'outperforms', 'method', 4, 'cited', 'cited'))
    else:
        edges.append(edge('cooccurrence', 'alternative', 'co_occurs_with', 'method', 4, 'none'))
    alignments = []
    if ids:
        for key, decision, reason in [
            ('method', 'merge', 'Both papers explicitly name the generic pulse sampling method; each experimental run stays source-local.'),
            ('copper', 'merge', 'Both explicitly use the material word copper; physical sample Q records remain distinct.'),
            ('sample', 'keep_separate', 'Same sample Q label, independent papers, different temperatures; no shared physical identity.'),
            ('metric', 'keep_separate', 'Absolute units in primary versus range normalization in secondary.'),
            ('ambiguous', 'unresolved', 'Both use AP without expansion; a lexical match does not establish a shared meaning.')]:
            i = 1 if key in ('method', 'sample') else 3 if key == 'ambiguous' else 2
            row = {'candidate_a': ids[key], 'candidate_b': key, 'decision': decision, 'basis': reason,
                   'evidence': [{'source_id': 'synthetic-primary', 'paragraph_id': 'a' + str(i), 'quote': texts['synthetic-primary'][i - 1]}, anchor(i)]}
            if decision == 'merge':
                row.update(criterion='exact_identity', identity_explanation=reason)
            if decision == 'unresolved':
                row['needed_evidence'] = 'Full expansion or explicit definition of AP in each paper.'
            alignments.append(row)
    return {'source_id': sid, 'nodes': nodes, 'edges': edges, 'alignments': alignments,
            'reviewed_paragraphs': [prefix + str(i) for i in range(1, 5)], 'uncertainty': []}


def main():
    p = argparse.ArgumentParser(); p.add_argument('--work', required=True); args = p.parse_args()
    work = Path(args.work).resolve()
    if (work / 'output/state.json').exists():
        raise SystemExit('Use a fresh --work directory to preserve previous runs')
    source, texts = build(work)
    audit_dir = work / 'network-denial'
    audit_dir.mkdir(exist_ok=True)
    # Actual process-level Python socket denial, inherited by all query subprocesses.
    (audit_dir / 'sitecustomize.py').write_text("import sys\ndef deny(event,args):\n    if event in ('socket.connect','socket.getaddrinfo','socket.bind'):\n        raise RuntimeError('Offline test denies '+event)\nsys.addaudithook(deny)\n", encoding='utf-8')
    env = dict(os.environ, PYTHONPATH=str(audit_dir), PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
    probe = subprocess.run([sys.executable, '-c', "import socket; socket.create_connection(('example.invalid',443))"], env=env, capture_output=True, text=True)
    if probe.returncode == 0 or 'Offline test denies' not in probe.stderr:
        raise SystemExit('Offline denial self-check failed')
    events = []
    started = datetime.now(timezone.utc).isoformat()
    def run(*command):
        argv = [sys.executable, '-B', str(ROOT / 'scripts/kg.py'), *command, '--output', str(work / 'output')]
        start = datetime.now(timezone.utc).isoformat()
        process = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', env=env, timeout=60)
        events.append({'command': argv, 'started_utc': start, 'finished_utc': datetime.now(timezone.utc).isoformat(),
                       'exit_code': process.returncode, 'stdout': process.stdout, 'stderr': process.stderr})
        write(work / 'events.json', events)
        if process.returncode:
            raise RuntimeError(process.stderr or process.stdout)
        return json.loads(process.stdout)
    run('prepare', '--case', str(source / 'case.json'), '--input-dir', str(source), '--task', str(source / 'task.md'), '--resources', str(source / 'resources.yaml'))
    primary = make_batch('synthetic-primary', texts)
    write(work / 'primary.json', primary)
    accepted = run('apply', '--batch', str(work / 'primary.json'))
    ids = accepted['key_to_id']
    baseline = json.loads((work / 'output/graph/graph.json').read_text(encoding='utf-8'))
    secondary = make_batch('synthetic-secondary', texts, ids)
    write(work / 'secondary.json', secondary)
    run('apply', '--batch', str(work / 'secondary.json'))
    replay = run('apply', '--batch', str(work / 'secondary.json'))
    if replay['status'] != 'unchanged':
        raise AssertionError('Batch replay must be idempotent')
    for spec in [
        {'query_id': 'q1', 'question': 'Which methods, samples, metrics and temperatures belong to each paper?', 'mode': 'compare'},
        {'query_id': 'q2', 'question': 'Which exact paragraph supports the primary finding?', 'mode': 'trace', 'target_id': ids['finding']},
        {'query_id': 'q3', 'question': 'Does pulse fitting outperform pulse sampling in the primary study?', 'mode': 'relation',
         'subject': ids['alternative'], 'relation': 'outperforms', 'object': ids['method']}]:
        write(work / (spec['query_id'] + '.json'), spec)
        run('query', '--spec', str(work / (spec['query_id'] + '.json')))
    final = run('finalize')
    run('validate')
    after = json.loads((work / 'output/graph/graph.json').read_text(encoding='utf-8'))
    before_ids = {n['node_id'] for n in baseline['nodes']}
    assert before_ids <= {n['node_id'] for n in after['nodes']}
    assert json.loads((work / 'output/queries/q3/result.json').read_text(encoding='utf-8'))['status'] == 'undetermined'
    # Exact same five selected candidate pairs, author-defined ground truth.
    gold = ['merge', 'merge', 'keep_separate', 'keep_separate', 'unresolved']
    predictions = [x['decision'] for x in secondary['alignments']]
    naive = ['merge'] * len(gold)
    summary = {'scope': 'Author-created synthetic example only; no formal cases or benchmark score',
               'started_utc': started, 'finished_utc': datetime.now(timezone.utc).isoformat(),
               'offline': {'method': 'Python audit hook denies socket connect/getaddrinfo/bind in CLI and inherited query workers; not OS-wide isolation', 'denial_probe_passed': True},
               'status': final['status'], 'validation': final, 'primary_ids_preserved': True, 'batch_replay_unchanged': True,
               'alignment_ablation': {'candidate_pairs': 5, 'ground_truth': gold, 'label_only_predictions': naive,
                    'label_only_agreements': sum(x == y for x, y in zip(naive, gold)), 'documented_decisions': predictions,
                    'documented_agreements': sum(x == y for x, y in zip(predictions, gold)),
                    'limitation': 'Hand-reviewed fixture decisions exercise enforcement; not automated alignment accuracy or a baseline-Agent comparison'},
               'result_sha256': hashlib.sha256((work / 'output/result.json').read_bytes()).hexdigest()}
    write(work / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
