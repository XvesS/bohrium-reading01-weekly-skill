"""Regression cases observed during independent review; no formal challenge inputs."""
import copy
import json
import math
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import hashlib
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'submission/src'))
from contracts import contract_schema,canonical_payload,field_schema,validate
from layout import analyze_layout
from structure import build_document
from validate_result import check


def line(text,x,y,end=None,bold=False,size=10):
    return {'text':text,'bbox':[x,y,end or x+180,y+10], 'font_size':size,
            'spans':[{'text':text,'bbox':[x,y,end or x+180,y+10],'font':'Helvetica-Bold' if bold else 'Helvetica','size':size}]}


class RegressionTests(unittest.TestCase):
    def test_local_schema_reference_and_required_only(self):
        original={'$ref':'#/$defs/Result','$defs':{'Result':{'type':'object','properties':{'blocks':{'type':'array'}},'required':['blocks']}}}
        schema,_=contract_schema(original)
        self.assertEqual(schema,original)
        self.assertEqual(field_schema(schema)['required'],['blocks'])
        self.assertEqual(validate({'blocks':[]},schema),[])
        self.assertTrue(validate({},schema))
        self.assertTrue(validate({},contract_schema({'required':['blocks']})[0]))
    def test_edited_anchor_and_invalid_geometry_rejected(self):
        b={'document_id':'d001','block_id':'b1','page':1,'bbox':[10,20,80,40],'text':'source'}
        source={'case_id':'example','blocks':[b],'status':'success','uncertainty':[],'change_records':[],
                'evidence':[{k:b[k] for k in ('document_id','block_id','page','bbox')}]}
        case={'case_id':'example','output_contract':{'type':'object'}}
        self.assertTrue(check(source,case)['valid'])
        edited=copy.deepcopy(source);edited['blocks'][0]['page']=200
        self.assertFalse(check(edited,case,source)['valid'])
        edited=copy.deepcopy(source);edited['blocks'][0]['bbox'][0]=float('nan')
        self.assertFalse(check(edited,case)['valid'])
        edited=copy.deepcopy(source);edited['evidence'][0]['block_id']='fabricated'
        self.assertFalse(check(edited,case)['valid'])
    def test_right_column_heading_is_not_spanning(self):
        lines=[]
        for row in range(8):
            lines.extend([line(f'left {row}',54,100+row*18,250),line(f'right {row}',316,100+row*18,510)])
        lines.extend([line('4 Discussion',54,259,118,True),line('left discussion',54,280,250),
                      line('References',316,236,370,True),line('reference entry',316,260,510)])
        result=analyze_layout(lines,612,792)
        ordered=[x['text'] for x in result['lines']]
        self.assertEqual(result['columns'],2)
        self.assertLess(ordered.index('left discussion'),ordered.index('right 0'))
        refs=next(x for x in result['lines'] if x['text']=='References')
        self.assertEqual(refs['column'],1)
    def test_one_bad_page_does_not_discard_good_page(self):
        doc={'pages':[{'page':1,'width':612,'height':792,'raw_text':'Source body.',
                       'lines':[line('Source body.',50,100)]},
                      {'page':2,'width':0,'height':0,'lines':[],'issues':[]}]}
        result=build_document(doc,'d001')
        self.assertTrue(any(b['text']=='Source body.' for b in result['blocks']))
        self.assertTrue(result['pages'][1]['issues'])
    def test_heading_context_and_ocr_characterization(self):
        lines=[line('Abstract',50,70,bold=True),line('Abstract content.',50,90),
               line('Introduction',50,130,bold=True),line('2014 English-French dataset has sentences.',50,160),
               line('References',50,300,bold=True),line('1. Smith A. Published work. 2020.',50,330)]
        native='\n'.join(x['text'] for x in lines)
        doc={'pages':[{'page':1,'width':612,'height':792,'raw_text':native,'lines':lines}]}
        result=build_document(doc,'d001')
        bytext={b['text']:b for b in result['blocks']}
        self.assertNotEqual(bytext['2014 English-French dataset has sentences.']['kind'],'section_heading')
        self.assertEqual(bytext['Introduction']['kind'],'section_heading')
        self.assertEqual(bytext['1. Smith A. Published work. 2020.']['kind'],'reference')
        doc['pages'][0].update(raw_native_text='',native_text_count=0,ocr_used=True)
        for l in lines:l['source']='ocr'
        result=build_document(doc,'d001')
        self.assertFalse(result['pages'][0]['has_text_layer'])
        self.assertEqual(result['coverage'][0]['text_layer_nonspace_chars'],0)
    def test_offline_network_guard_actually_denies_connections(self):
        code="import sys,socket;sys.path.insert(0,'submission/src');from runtime import offline_guard;offline_guard();socket.create_connection(('127.0.0.1',9))"
        ran=subprocess.run([sys.executable,'-B','-c',code],cwd=ROOT,capture_output=True,text=True)
        self.assertNotEqual(ran.returncode,0)
        self.assertIn('Offline parsing: network access disabled',ran.stderr)
    def test_finalization_refreshes_manifest_hashes(self):
        case=ROOT/'authoring/cases/article_two_column.json'
        with tempfile.TemporaryDirectory(prefix='skill-finalize-') as temp:
            output=Path(temp)/'output'
            cmd=[sys.executable,'-B',str(ROOT/'submission/src/reproduce.py'),'--case',str(case),
                 '--task',str(ROOT/'authoring/task.md'),'--resources',str(ROOT/'authoring/resources.yaml'),
                 '--output',str(output),'--work',str(Path(temp)/'work'),'--offline']
            subprocess.run(cmd,cwd=ROOT,capture_output=True,check=True)
            path=output/'result.json';result=json.loads(path.read_text(encoding='utf-8'))
            result['change_records'].append({'operation':'test_review_annotation','reason':'Actual regression-test edit; source text untouched'})
            path.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
            subprocess.run(cmd+['--finalize'],cwd=ROOT,capture_output=True,check=True)
            manifest=json.loads((output/'arm_manifest.json').read_text(encoding='utf-8'))
            for artifact in manifest['execution']['artifacts']:
                expected=hashlib.sha256((output/artifact['path']).read_bytes()).hexdigest()
                self.assertEqual(artifact['checksum_sha256'],expected)
    def test_native_deadline_stops_before_next_page(self):
        from pdf_backend import extract_document
        result=extract_document(str(ROOT/'authoring/fixtures/article_two_column.pdf'),deadline=time.monotonic()-1)
        self.assertEqual(result['pages'],[])
        self.assertTrue(result['issues'])
    def test_namespaced_poppler_and_unknown_font(self):
        from pdf_backend import _parse_poppler_page
        xml='''<html xmlns="http://www.w3.org/1999/xhtml"><body><doc><page width="612" height="792"><flow><block><line xMin="50" yMin="100" xMax="160" yMax="112"><word xMin="50" yMin="100" xMax="95" yMax="112">Source</word><word xMin="100" yMin="100" xMax="160" yMax="112">evidence.</word></line></block></flow></page></doc></body></html>'''
        page,_=_parse_poppler_page(xml,1)
        result=build_document({'pages':[page]},'d001')
        self.assertEqual(result['blocks'][0]['text'],'Source evidence.')
        self.assertEqual(result['coverage'][0]['relative_difference'],0)


if __name__=='__main__':unittest.main()
