"""Author engineering fixtures, NOT formal scientific cases or baseline scores."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'submission/scripts'))
from core import process, digest, normalize, surface_in
from contracts import write_json, project, validate as contract_validate, _basic_validate
from run import build
from validate import validate_output
from serialize import dataset, jsonld, trig, parse_trig
CV=json.loads((ROOT/'submission/cv/relations.json').read_text('utf-8'))


def fixture(n=1):
    source={'source_id':'s1','path':'author_fixture.txt','sha256':'0'*64,'title':'Synthetic engineering fixture', 'authors':['Fixture Generator'], 'year':2026,'version':'fixture-v1','identifiers':['urn:fixture:1'],'venue':'not a publication','extraction_method':'plain_text'}
    paras=[]; claims=[]
    for i in range(n):
        subject=f'Compound A{i}'; quote=f'{subject} inhibits enzyme B in vitro.'; pid=f'p{i}'
        paras.append({'source_id':'s1','para_id':pid,'text':quote,'location':{'page':None,'section_id':'fixture','para_id':pid,'bbox':None,'figure_or_table_id':None,'row':None,'column':None}})
        claims.append({'key':str(i),'subject':{'label':subject,'type':'compound'},'object':{'label':'enzyme B','type':'protein'},'predicate':{'relation':'inhibits','polarity':'positive','direction':'subject_to_object'},'qualifiers':{'system':'in vitro'},'claim_text':quote,'assertion_type':'direct_evidence','falsification_test':'Observe no inhibition under the same conditions.','confidence':{'level':'high','basis':'Exact explicit relation in the synthetic test.'},'evidence':[{'source_id':'s1','para_id':pid,'quote':quote,'role_surfaces':{'subject':[subject],'predicate':['inhibits'],'object':['enzyme B']},'qualifier_surfaces':{'system':['in vitro']},'voice':'active','evidence_type':'direct','rationale':None,'semantic_review':{'atomic':True,'entailed':True,'direction_checked':True,'scope_preserved':True,'minimal':True,'basis':'Synthetic known-good single relation, all conditions and role surfaces included.'}}]})
    return {'sources':[],'assertions':claims,'coverage':{'complete':True,'scope':'author engineering fixture','reviewed_candidate_ids':[f'c{i}' for i in range(n)],'excluded':[]}},paras,{'sources':[source],'issues':[]}


class CoreChecks(unittest.TestCase):
    def run_fixture(self,d,p,s): return process(d,p,s,CV)
    def categories(self,r): return {i['category'] for q in r['qc']['items'] for i in q['issues']}
    def test_clean_roles_scope(self):
        r=self.run_fixture(*fixture());self.assertEqual(r['qc']['metrics']['pass_rate'],1)
    def test_word_boundary(self):
        self.assertFalse(surface_in('A','ATP')); self.assertTrue(surface_in('TP53','TP53 protein'))
    def test_normalization_preserves_science(self):
        self.assertEqual(normalize('inhi-\nbits  B'),'inhibits B');self.assertNotEqual(normalize('5-10 mg'),normalize('510 mg'))
        self.assertNotEqual(digest({'x':'TP53'}),digest({'x':'tp53'}))
    def test_paraphrase_rejected(self):
        d,p,s=fixture();d['assertions'][0]['evidence'][0]['quote']='Compound A0 suppresses enzyme B in vitro.'
        r=self.run_fixture(d,p,s);self.assertIn('insufficient',self.categories(r));self.assertEqual(r['qc']['metrics']['verbatim_rate'],0)
    def test_wrong_anchor_rejected(self):
        d,p,s=fixture();d['assertions'][0]['evidence'][0]['para_id']='other';self.assertIn('insufficient',self.categories(self.run_fixture(d,p,s)))
    def test_missing_qualifier(self):
        d,p,s=fixture();d['assertions'][0]['qualifiers']={};self.assertIn('overbroad',self.categories(self.run_fixture(d,p,s)))
    def test_false_role_entity(self):
        d,p,s=fixture();d['assertions'][0]['subject']['label']='Compound Z';self.assertIn('subject_ambiguous',self.categories(self.run_fixture(d,p,s)))
    def test_passive_inversion(self):
        d,p,s=fixture();q='enzyme B is inhibited by Compound A0 in vitro.';p[0]['text']=q;e=d['assertions'][0]['evidence'][0];e.update(quote=q,voice='active');e['role_surfaces']['predicate']=['inhibited']
        self.assertIn('relation_error',self.categories(self.run_fixture(d,p,s)));e['voice']='passive';self.assertNotIn('relation_error',self.categories(self.run_fixture(d,p,s)))
    def test_nonminimal_clause(self):
        d,p,s=fixture();q=p[0]['text']+' This result is important.';p[0]['text']=q;d['assertions'][0]['evidence'][0]['quote']=q
        r=self.run_fixture(d,p,s);self.assertTrue(r['evidence'][0]['span_check']['removable_clause_indices']);self.assertIn('insufficient',self.categories(r))
    def test_negation_conflict(self):
        d,p,s=fixture();q='Compound A0 does not inhibit enzyme B in vitro.';p[0]['text']=q;e=d['assertions'][0]['evidence'][0];e['quote']=q;e['role_surfaces']['predicate']=['inhibit']
        self.assertIn('conflict',self.categories(self.run_fixture(d,p,s)))
    def test_duplicate_preserves_evidence(self):
        d,p,s=fixture();b=copy.deepcopy(d['assertions'][0]);b['key']='dup';b['evidence'][0]['para_id']='p2';p.append({**p[0],'para_id':'p2','location':{**p[0]['location'],'para_id':'p2'}});d['assertions'].append(b)
        r=self.run_fixture(d,p,s);self.assertEqual(len(r['assertions']),1);self.assertEqual(len(r['evidence']),2)
    def test_different_qualifiers_not_merged(self):
        d,p,s=fixture();b=copy.deepcopy(d['assertions'][0]);b['key']='different';b['qualifiers']['dose']='10 mg';d['assertions'].append(b);self.assertEqual(len(self.run_fixture(d,p,s)['assertions']),2)
    def test_opposite_polarity_retained(self):
        d,p,s=fixture();b=copy.deepcopy(d['assertions'][0]);b['key']='negative';b['predicate']['polarity']='negative';d['assertions'].append(b)
        r=self.run_fixture(d,p,s);self.assertEqual(len(r['assertions']),2);self.assertTrue(all(a['links'][0]['relation']=='conflicts_with' for a in r['assertions']))
    def test_missing_metadata_flagged(self):
        d,p,s=fixture();s['sources'][0]['version']='not_reported';self.assertIn('missing_source',self.categories(self.run_fixture(d,p,s)))
    def test_figure_inexact_flagged(self):
        d,p,s=fixture();d['assertions'][0]['evidence'][0]['location']={'figure_or_table_id':'Figure 3'};self.assertIn('insufficient',self.categories(self.run_fixture(d,p,s)))
    def test_indirect_needs_rationale(self):
        d,p,s=fixture();d['assertions'][0]['assertion_type']='inferred';d['assertions'][0]['evidence'][0]['evidence_type']='indirect';self.assertIn('insufficient',self.categories(self.run_fixture(d,p,s)))
    def test_content_ids_stable(self):
        d,p,s=fixture(2);r=self.run_fixture(d,p,s);d['assertions'].reverse();r2=self.run_fixture(d,p,s);self.assertEqual([a['assert_id'] for a in r['assertions']],[a['assert_id'] for a in r2['assertions']])
    def test_duplicate_alias_order_stable(self):
        d,p,s=fixture();b=copy.deepcopy(d['assertions'][0]);b['key']='dup';b['subject']['aliases']=['A0'];d['assertions'].append(b)
        r=self.run_fixture(d,p,s);d['assertions'].reverse();r2=self.run_fixture(d,p,s)
        self.assertEqual(r['assertions'][0]['np_uri'],r2['assertions'][0]['np_uri']);self.assertIn('A0',r['assertions'][0]['subject']['aliases'])
    def test_review_flags_outside_identity(self):
        d,p,s=fixture();e=copy.deepcopy(d['assertions'][0]['evidence'][0]);e['para_id']='p2';p.append({**p[0],'para_id':'p2','location':{**p[0]['location'],'para_id':'p2'}});d['assertions'][0]['evidence'].append(e)
        r=self.run_fixture(d,p,s);e['figure_locator_review']=True;r2=self.run_fixture(d,p,s)
        self.assertEqual(r['assertions'][0]['np_uri'],r2['assertions'][0]['np_uri'])
    def test_closed_nested_contract(self):
        c={'case_id':'x','status':'success','assertions':[1],'evidence':[2],'publication_info':{},'uncertainty':[],'change_records':[]}
        schema={'type':'object','properties':{'payload':{'type':'object'}},'required':['payload'],'additionalProperties':False}
        result,errors=project(c,schema,{'/payload/claims':'/assertions','/payload/evidence':'/evidence'})
        self.assertEqual(errors,[]);self.assertEqual(result,{'payload':{'claims':[1],'evidence':[2]}})
    def test_offline_dynamic_reference(self):
        for key in ('$ref','$dynamicRef','$recursiveRef'):
            self.assertTrue(contract_validate({}, {'$schema':'https://json-schema.org/draft/2020-12/schema',key:'https://offline-fixture.invalid/schema'}))
    def test_stdlib_local_root_reference(self):
        schema={'type':'object','properties':{'next':{'$ref':'#'}}}
        self.assertEqual(_basic_validate({'next':{}},schema,schema),[])
    def test_stdlib_reference_siblings(self):
        schema={'$schema':'https://json-schema.org/draft/2020-12/schema','$defs':{'base':{'type':'object'}},'$ref':'#/$defs/base','required':['payload']}
        self.assertTrue(_basic_validate({},schema,schema));self.assertTrue(contract_validate({},schema))
        self.assertEqual(_basic_validate({'payload':1},schema,schema),[])
    def test_empty_rate_null(self):
        d,p,s=fixture(0);self.assertIsNone(self.run_fixture(d,p,s)['qc']['metrics']['pass_rate'])
    def test_rdf_four_graphs(self):
        r=self.run_fixture(*fixture());r['publication_info']['extracted_at']='2026-11-28T00:00:00+00:00';g=dataset(r)
        self.assertEqual(len(g),4);self.assertEqual(jsonld(g),jsonld(parse_trig(trig(g))))
    def test_export_replay_tamper_and_schema(self):
        d,p,s=fixture(20)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/'work';out=root/'output';work.mkdir()
            write_json(root/'case.json',{'case_id':'author-fixture','output_contract':{'required_fields':['case_id','status','assertions','evidence','uncertainty','change_records']}})
            write_json(work/'sources.json',s);write_json(root/'draft.json',d)
            for filename,data in [('paragraphs.jsonl',p),('candidates.jsonl',[{'candidate_id':f'c{i}'} for i in range(20)])]: (work/filename).write_text(''.join(json.dumps(x)+'\n' for x in data),'utf-8')
            build(root/'case.json',work,out,root/'draft.json')
            self.assertEqual(validate_output(out,strict=True)['errors'],[])
            before={x.relative_to(out).as_posix():x.read_bytes() for x in out.rglob('*') if x.is_file()}
            build(root/'case.json',work,out,root/'draft.json')
            self.assertTrue(all((out/name).read_bytes()==raw for name,raw in before.items()))
            result=json.loads((out/'result.json').read_text());result['assertions']=[];result['evidence']=[];write_json(out/'result.json',result)
            self.assertFalse(validate_output(out,strict=True)['valid'])
            build(root/'case.json',work,out,root/'draft.json')
            a=json.loads((out/'assertions.jsonl').read_text().splitlines()[0]);a['subject']['label']='TAMPERED'
            lines=(out/'assertions.jsonl').read_text().splitlines();lines[0]=json.dumps(a);(out/'assertions.jsonl').write_text('\n'.join(lines)+'\n')
            self.assertFalse(validate_output(out)['valid'])
            c=json.loads((root/'case.json').read_text());c['output_contract']['required_fields'].append('unknown_field');write_json(root/'case2.json',c)
            # Reusing a work dir for changed case is forbidden, rather than claiming a replay.
            with self.assertRaises(ValueError): build(root/'case2.json',work,out,root/'draft.json')


if __name__=='__main__':
    def deny_network(event,args):
        if event in ('socket.connect','socket.getaddrinfo'): raise RuntimeError('Author test denied network: '+event)
    sys.addaudithook(deny_network)
    unittest.main(verbosity=2)
