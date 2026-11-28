"""Author-only official platform transport. Credentials never enter the bundle/logs."""
import argparse
import json
import os
from pathlib import Path
import requests

ROOT=Path(__file__).resolve().parents[1]
CHALLENGE='product-arena-09-0e8befd4'
STATE=ROOT/'authoring/private_submission_receipt.json'


def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['create','upload','submit','status']);p.add_argument('--bundle');p.add_argument('--trace');args=p.parse_args()
    token=os.environ.get('PLAYGROUND_TOKEN') or (Path.home()/'.playground/token').read_text(encoding='utf-8').strip()
    session=requests.Session();session.headers['Authorization']='Bearer '+token
    base='https://play.bohrium.com';state=json.loads(STATE.read_text('utf-8')) if STATE.exists() else {}
    if args.action=='create':
        if state.get('attempt_id'): raise SystemExit('An attempt already exists; inspect it before creating another')
        data={'type':'agent','status':'draft','outcome':'partial','harness':'codex','method':'Offline atomic assertion extraction with evidence/QC certificates and contract-first nanopublication exports',
              'detail':'Reusable Skill with public-domain examples and measured author checks only; no prepared official-case answers. Official three-case evaluation pending. GitHub link is in GITHUB_URL.txt.'}
        response=session.post(base+'/api/challenges/'+CHALLENGE+'/attempts',files={k:(None,v) for k,v in data.items()},timeout=60)
    else:
        aid=state.get('attempt_id')
        if not aid: raise SystemExit('No saved attempt_id')
        url=base+'/api/attempts/'+str(aid)
        if args.action=='upload':
            with open(args.bundle,'rb') as file: response=session.post(url+'/bundle',files={'bundle':(Path(args.bundle).name,file,'application/zip')},timeout=90)
        elif args.action=='submit':
            files={}
            if args.trace: files['trace']=(None,Path(args.trace).read_text('utf-8'))
            response=session.post(url+'/submit',files=files or None,timeout=90)
        else: response=session.get(url,timeout=60)
    try: body=response.json()
    except ValueError: body={'response':response.text[:3000]}
    if args.action=='create' and response.ok:
        obj=body.get('attempt',body);state['attempt_id']=obj.get('id',body.get('attempt_id'))
    state.setdefault('responses',[]).append({'action':args.action,'http_status':response.status_code,'body':body})
    STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n','utf-8')
    print(json.dumps({'action':args.action,'http_status':response.status_code,'attempt_id':state.get('attempt_id'),'body':body},ensure_ascii=False))
    raise SystemExit(0 if response.ok else 1)


if __name__=='__main__':main()
