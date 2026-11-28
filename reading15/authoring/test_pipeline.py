"""Adversarial integration checks on author-created data, never official cases."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'submission'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import kg
from validate import validate_graph

spec = importlib.util.spec_from_file_location('synthetic_demo', ROOT / 'examples/demo.py')
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.source, self.texts = demo.build(self.work)
        self.output = self.work / 'output'
        self.invoke('prepare', '--case', str(self.source / 'case.json'), '--input-dir', str(self.source),
                    '--task', str(self.source / 'task.md'), '--resources', str(self.source / 'resources.yaml'))
        self.primary = demo.make_batch('synthetic-primary', self.texts)
        demo.write(self.work / 'primary.json', self.primary)
        self.ids = self.invoke('apply', '--batch', str(self.work / 'primary.json'))['key_to_id']

    def invoke(self, *args, expected=0):
        proc = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/kg.py'), *args, '--output', str(self.output)],
                              capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return json.loads(proc.stdout if proc.returncode == 0 else proc.stderr)

    def apply_secondary(self):
        batch = demo.make_batch('synthetic-secondary', self.texts, self.ids)
        demo.write(self.work / 'secondary.json', batch)
        return self.invoke('apply', '--batch', str(self.work / 'secondary.json'))

    def test_bad_quote_transaction_preserves_primary(self):
        old = (self.output / 'nodes.jsonl').read_bytes()
        batch = demo.make_batch('synthetic-secondary', self.texts, self.ids)
        batch['nodes'][0]['anchor']['quote'] = 'Invented source sentence'
        demo.write(self.work / 'bad.json', batch)
        self.invoke('apply', '--batch', str(self.work / 'bad.json'), expected=2)
        self.assertEqual((self.output / 'nodes.jsonl').read_bytes(), old)
        self.assertFalse((self.output / 'baseline/graph.json').exists())

    def test_cross_source_instance_merge_is_rejected(self):
        batch = demo.make_batch('synthetic-secondary', self.texts, self.ids)
        row = batch['alignments'][2]
        row.update(decision='merge', criterion='exact_identity', identity_explanation='Same label')
        demo.write(self.work / 'bad.json', batch)
        result = self.invoke('apply', '--batch', str(self.work / 'bad.json'), expected=2)
        self.assertIn('concepts', result['error'])

    def test_missing_manifest_and_root_metadata_do_not_spread(self):
        (self.source / 'corpus-manifest.json').unlink()
        secondary = json.loads((self.source / 'secondary-material.json').read_text(encoding='utf-8'))
        for field in ('doi', 'title', 'authors'):
            secondary.pop(field)
        demo.write(self.source / 'secondary-material.json', secondary)
        case = json.loads((self.source / 'case.json').read_text(encoding='utf-8'))
        case.update(doi='10.0000/synthetic-primary', title='Primary only', authors=['Primary author'])
        demo.write(self.source / 'case.json', case)
        context = kg.prepare(self.source / 'case.json', self.source, self.work / 'fresh')
        second = next(s for s in context['sources'] if s['source_id'] == 'synthetic-secondary')
        self.assertEqual(second['doi'], 'not_reported')
        self.assertEqual(second['authors'], 'not_reported')
        self.assertEqual(context['status'], 'partial')

    def test_stale_query_hash_and_real_unknown(self):
        spec = {'query_id': 'q', 'question': 'Did primary pulse fitting outperform pulse sampling?', 'mode': 'relation',
                'subject': self.ids['alternative'], 'relation': 'outperforms', 'object': self.ids['method']}
        demo.write(self.work / 'q.json', spec)
        result = self.invoke('query', '--spec', str(self.work / 'q.json'))
        self.assertEqual(result['status'], 'undetermined')
        self.assertTrue(result['evidence'])
        self.apply_secondary()
        check = validate_graph(self.output, final=True)
        self.assertFalse(check['valid'])
        self.assertTrue(any('hash' in e.lower() or 'sha256' in e.lower() for e in check['errors']), check)

    def test_direct_cited_and_cooccurrence_are_distinct(self):
        self.apply_secondary()
        edges = kg.rows(self.output / 'edges.jsonl')
        cited = next(e for e in edges if e['evidence_strength'] == 'cited')
        spec = {'query_id': 'q', 'question': 'Was this comparison established by this paper?', 'mode': 'relation',
                'subject': cited['subject'], 'relation': cited['relation'], 'object': cited['object']}
        result = kg.run_query(self.output, spec)
        self.assertEqual(result['status'], 'undetermined')
        self.assertIn(cited['edge_id'], result['answer']['candidate_edges'])
        cited['evidence_strength'] = 'direct'
        kg.save_rows(self.output / 'edges.jsonl', edges)
        check = validate_graph(self.output)
        self.assertFalse(check['valid'])

    def test_domain_range_and_exact_anchor(self):
        edges = kg.rows(self.output / 'edges.jsonl')
        edges[0]['relation'] = 'outperforms'
        edges[0]['object'] = self.ids['sample']
        kg.save_rows(self.output / 'edges.jsonl', edges)
        self.assertFalse(validate_graph(self.output)['valid'])

    def test_unknown_contract_field_does_not_pass(self):
        context = kg.read(self.output / 'context.json')
        context['output_contract']['properties']['novel_required_field'] = {'type': 'string'}
        context['output_contract']['required'].append('novel_required_field')
        kg.write_json(self.output / 'context.json', context)
        proc = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/kg.py'), 'finalize', '--output', str(self.output)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 2)
        check = kg.read(self.output / 'contract_validation.json')
        self.assertFalse(check['valid'])
        self.assertTrue(any('novel_required_field' in e for e in check['errors']))


if __name__ == '__main__':
    unittest.main()
