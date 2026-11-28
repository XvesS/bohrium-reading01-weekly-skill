"""Audit and package only reusable UTF-8 Skill resources, never formal answers."""
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SKILL=ROOT/'submission'


def main():
    files=[]
    for path in sorted(SKILL.rglob('*')):
        if path.is_symlink(): raise SystemExit('Symlink forbidden: '+str(path))
        if not path.is_file() or '__pycache__' in path.parts: continue
        data=path.read_bytes();data.decode('utf-8')
        if len(data)>500000: raise SystemExit('Per-file cap exceeded: '+str(path))
        if re.search(rb'\b(?:asp_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})',data): raise SystemExit('Credential scan failed')
        files.append((path,data))
    total=sum(len(data) for _,data in files)
    if len(files)>50 or total>2000000: raise SystemExit('Resource cap exceeded')
    dist=ROOT/'dist';dist.mkdir(exist_ok=True)
    archive=dist/'reading14-nanopublication-skill.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
        for path,data in files:
            info=zipfile.ZipInfo(path.relative_to(SKILL).as_posix(),date_time=(2026,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,data)
    audit={'scope':'Skill resources only; no official inputs/outputs','file_count':len(files),'total_utf8_bytes':total,'largest_file_bytes':max(len(data) for _,data in files),
           'symlinks':0,'archive':str(archive),'zip_bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
           'files':[{'path':p.relative_to(SKILL).as_posix(),'bytes':len(d),'sha256':hashlib.sha256(d).hexdigest()} for p,d in files]}
    (ROOT/'authoring/package_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n','utf-8')
    print(json.dumps({k:v for k,v in audit.items() if k!='files'},ensure_ascii=False))


if __name__=='__main__':main()
