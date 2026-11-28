"""Expanded JSON-LD and a strict, directly parseable full-IRI TriG subset."""
import json
import re
from urllib.parse import quote

NP = 'http://www.nanopub.org/nschema#'
RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
PROV = 'http://www.w3.org/ns/prov#'
DCT = 'http://purl.org/dc/terms/'
V = 'urn:np-skill:v1:'


def iri(value):
    # Encode unsafe IRI characters, preserving URI semantics and scientific case.
    return quote(str(value),safe=':/#?&=%+@;,_~.-')


def dataset(result):
    graphs={}
    def add(g,s,p,o,resource=False):
        graphs.setdefault(iri(g),[]).append((iri(s),iri(p),{'@id':iri(o)} if resource else {'@value':str(o)}))
    sources={s['paper_id']:s for s in result['publication_info']['sources']}
    evidence={e['evidence_id']:e for e in result['evidence']}
    for a in result['assertions']:
        u=a['np_uri']; ag=u+'#assertion'; pg=u+'#provenance'; ig=u+'#pubinfo'; h=u+'#head'; aid=a['assert_id']
        add(h,u,RDF+'type',NP+'Nanopublication',True)
        for pred,graph in [('hasAssertion',ag),('hasProvenance',pg),('hasPublicationInfo',ig)]: add(h,u,NP+pred,graph,True)
        # Reified claims keep negated/conditional statements from becoming unconditional RDF facts.
        add(ag,aid,RDF+'type',RDF+'Statement',True)
        add(ag,aid,RDF+'subject',a['subject']['id'],True)
        add(ag,aid,RDF+'predicate',V+'relation/'+a['predicate']['relation'],True)
        objs=a['object'] if isinstance(a['object'],list) else [a['object']]
        for ob in objs: add(ag,aid,RDF+'object',ob['id'],True)
        for ent in [a['subject'],*objs]:
            add(ag,ent['id'],V+'label',ent['label']); add(ag,ent['id'],V+'entityType',ent['type'])
        for k in ('polarity','direction','cv_version'): add(ag,aid,V+k,a['predicate'][k])
        add(ag,aid,V+'claimText',a['claim_text']); add(ag,aid,V+'assertionType',a['assertion_type'])
        for k,v in sorted(a['qualifiers'].items()): add(ag,aid,V+'qualifier/'+iri(k),json.dumps(v,ensure_ascii=False,sort_keys=True) if not isinstance(v,str) else v)
        for link in a['links']: add(ag,aid,V+link['relation'],link['target'],True)
        add(pg,ag,PROV+'wasGeneratedBy',V+'extractor/1.0.0',True)
        for eid in a['evidence_ids']:
            e=evidence[eid]; add(pg,ag,PROV+'wasDerivedFrom',eid,True)
            add(pg,eid,V+'supports',aid,True); add(pg,eid,V+'quote',e['quote'])
            add(pg,eid,PROV+'hadPrimarySource',e['paper_id'],True)
            add(pg,eid,V+'evidenceType',e['evidence_type'])
            if e.get('rationale'): add(pg,eid,V+'rationale',e['rationale'])
            for k,v in sorted(e['location'].items()):
                if v is not None: add(pg,eid,V+k,json.dumps(v,ensure_ascii=False) if not isinstance(v,str) else v)
            paper=sources.get(e['paper_id'],{})
            for k in ('title','year','venue','version','sha256'):
                if paper.get(k) is not None: add(ig,e['paper_id'],V+k,paper[k])
            for au in paper.get('authors',[]): add(ig,e['paper_id'],DCT+'creator',au)
            for ident in paper.get('identifiers',[]): add(ig,e['paper_id'],DCT+'identifier',ident)
        add(ig,u,DCT+'creator',V+'extractor/1.0.0',True)
        add(ig,u,V+'contentIdentifier',u)
        add(ig,u,V+'created',result['publication_info'].get('extracted_at','not_reported'))
    return graphs


def jsonld(graphs):
    out=[]
    for graph,triples in sorted(graphs.items()):
        nodes={}
        for s,p,o in triples:
            node=nodes.setdefault(s,{'@id':s}); node.setdefault(p,[])
            if o not in node[p]: node[p].append(o)
        out.append({'@id':graph,'@graph':[nodes[s] for s in sorted(nodes)]})
    return out  # Expanded JSON-LD: no network context resolution.


def trig(graphs):
    lines=[]
    for graph,triples in sorted(graphs.items()):
        lines.append('<'+graph+'> {')
        for s,p,o in sorted(triples,key=lambda t:json.dumps(t,sort_keys=True)):
            obj='<'+o['@id']+'>' if '@id' in o else json.dumps(o['@value'],ensure_ascii=False)
            lines.append(f'  <{s}> <{p}> {obj} .')
        lines.append('}')
    return '\n'.join(lines)+'\n'


def parse_trig(text):
    """Parse the emitted full-IRI/literal TriG subset; reject everything else."""
    graphs={}; current=None
    for line in text.splitlines():
        line=line.strip()
        if not line: continue
        if line=='}':
            if current is None: raise ValueError('Unexpected graph close')
            current=None; continue
        head=re.fullmatch(r'<([^<>\s]+)>\s*\{',line)
        if head:
            if current is not None: raise ValueError('Nested graph')
            current=head[1]; graphs.setdefault(current,[]); continue
        match=re.fullmatch(r'<([^<>\s]+)> <([^<>\s]+)> (.+) \.',line)
        if current is None or not match: raise ValueError('Outside supported TriG grammar: '+line[:100])
        s,p,obj=match.groups()
        if obj.startswith('<') and obj.endswith('>'): value={'@id':obj[1:-1]}
        else:
            value={'@value':json.loads(obj)}
            if not isinstance(value['@value'],str): raise ValueError('Literal must be string')
        graphs[current].append((s,p,value))
    if current is not None: raise ValueError('Unclosed graph')
    return graphs
