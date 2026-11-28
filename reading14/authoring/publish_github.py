"""Publish this task through an isolated Git index, preserving the working tree."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
REPO=ROOT.parent
BRANCH='codex/reading14-nanopublication'


def git(*args,env=None,input=None):
    p=subprocess.run(['git',*args],cwd=REPO,env=env,input=input,capture_output=True)
    if p.returncode: raise RuntimeError(p.stderr.decode('utf-8',errors='replace'))
    return p.stdout.decode('utf-8').strip()


def main():
    # Fetch only; do not change the current branch, index or user files.
    git('fetch','origin','main')
    base=git('rev-parse','FETCH_HEAD')
    files=[p for p in (ROOT/'submission').rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    files += [ROOT/name for name in ['README.md','.gitignore','authoring/test_core.py','authoring/test_intake.py','authoring/package_skill.py','authoring/run_author_checks.py','authoring/submit_skill.py','authoring/publish_github.py','authoring/fix_verification.md','authoring/final_delta_review.md']]
    with tempfile.TemporaryDirectory(prefix='reading14-git-') as tmp:
        env=dict(os.environ);env['GIT_INDEX_FILE']=str(Path(tmp)/'index')
        git('read-tree',base,env=env)
        for path in sorted(files):
            if path.is_symlink(): raise RuntimeError('No symlinks')
            data=path.read_bytes();data.decode('utf-8')
            blob=git('hash-object','-w','--stdin',input=data)
            git('update-index','--add','--cacheinfo','100644',blob,path.relative_to(REPO).as_posix(),env=env)
        tree=git('write-tree',env=env)
        commit=git('commit-tree',tree,'-p',base,'-m','Add offline Nanopublication Skill with source-bound evidence and reproducible QC')
    # No force: an unexpected pre-existing branch is not overwritten.
    git('push','origin',commit+':refs/heads/'+BRANCH)
    receipt={'base_commit':base,'commit':commit,'branch':BRANCH,'files':len(files),'url':'https://github.com/XvesS/bohrium-reading01-weekly-skill/tree/'+BRANCH+'/reading14/submission'}
    (ROOT/'authoring/private_github_receipt.json').write_text(json.dumps(receipt,indent=2)+'\n','utf-8')
    print(json.dumps(receipt))


if __name__=='__main__':main()
