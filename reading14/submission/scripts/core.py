"""Offline evidence checks. Mechanical certificates are not entailment proofs."""
import copy
import hashlib
import json
import re
import unicodedata

VERSION = '1.0.0'
CATEGORIES = ('overbroad', 'insufficient', 'relation_error', 'subject_ambiguous', 'missing_source', 'conflict')
NEGATION = re.compile(r'\b(?:not|no|neither|never|without)\b|未|不|无', re.I)
PRONOUN = re.compile(r'^(?:it|they|this|these|those|this study|the authors|we|our study|它|他们|本研究|作者)$', re.I)
UNIVERSAL = re.compile(r'\b(?:all|always|every|universally)\b|所有|总是|任何', re.I)
SCOPE = re.compile(r'\bin vitro\b|\bin vivo\b|\bin mice\b|\bin humans?\b|\bat pH\s*[\d.]+|\b(?:may|might|possibly|suggests?)\b|\b(?:at|for)\s+(?:doses?\s*)?[<>≤≥]?\s*\d+(?:\.\d+)?\s*(?:mg|uM|μM|µM|mM|hours?|days?|°C)\b|体外|小鼠|可能', re.I)


def normalize(text):
    text = unicodedata.normalize('NFC', str(text)).replace('\u00ad', '')
    text = re.sub(r'(?<=[A-Za-z])-\s*\n\s*(?=[a-z])', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def canonical(value):
    """NFC, whitespace folding; preserve case, numerical values and scientific units."""
    if isinstance(value, str): return normalize(value)
    if isinstance(value, dict): return {k: canonical(v) for k, v in sorted(value.items())}
    if isinstance(value, list): return [canonical(v) for v in value]
    if isinstance(value, float):
        # No unit conversion or precision rounding that could change a scientific claim.
        if not (-float('inf') < value < float('inf')): raise ValueError('Non-finite number')
        return 0.0 if value == 0 else value
    return value


def dumps(value): return json.dumps(canonical(value), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
def digest(value): return hashlib.sha256(dumps(value).encode('utf-8')).hexdigest()


def surface_in(surface, text):
    surface, text = normalize(surface), normalize(text)
    if not surface: return False
    # Substring roles such as A in ATP are never accepted; CJK has no word separators.
    if re.search(r'[\u3400-\u9fff]', surface): return surface in text
    return re.search(r'(?<!\w)' + re.escape(surface) + r'(?!\w)', text) is not None


def entity(value):
    if not isinstance(value, dict) or not value.get('label') or not value.get('type'):
        raise ValueError('Each entity needs nonempty label and type')
    v = canonical(copy.deepcopy(value))
    v.setdefault('id', 'urn:entity:sha256:' + digest({'label':v['label'], 'type':v['type']}))
    v['aliases'] = sorted(set(v.get('aliases', [])))
    return v


def objects(assertion):
    obj = assertion['object']
    return obj if isinstance(obj, list) else [obj]


def claim_key(a, polarity=True):
    p = a['predicate']
    key = [a['subject']['id'], p['relation'], sorted(o['id'] for o in objects(a)), p['direction'], a['qualifiers']]
    if polarity: key.append(p['polarity'])
    return dumps(key)


def problem(category, reason, evidence_id=None):
    return {'category':category, 'reason':reason, **({'evidence_id':evidence_id} if evidence_id else {})}


def provenance_identity(e, source):
    return {k:e.get(k) for k in ('source_id','para_id','quote','location','evidence_type','rationale')} | {
        'paper_id':source.get('paper_id'),'source_sha256':source.get('sha256'),'version':source.get('version')}


def merge_entities(target, incoming):
    """Same explicit identity: retain all labels as sorted aliases, deterministically."""
    labels=set(target.get('aliases',[])+incoming.get('aliases',[])+[target['label'],incoming['label']])
    target['label']=min(target['label'],incoming['label'])
    target['aliases']=sorted(labels-{target['label']})


def check_evidence(a, ev, paragraphs, sources, cv):
    e = copy.deepcopy(ev); errors = []
    source_id, para_id = e.get('source_id'), e.get('para_id')
    para = paragraphs.get((source_id, para_id))
    quote = normalize(e.get('quote', ''))
    text = normalize(para['text']) if para else ''
    verbatim = bool(quote and para and quote in text)
    if not verbatim: errors.append(problem('insufficient', 'paraphrased_or_absent: quote is not a normalized substring at the declared source paragraph'))
    # Trust location from extraction; preserve only more precise supplied figure/table detail.
    location = copy.deepcopy(para.get('location', {})) if para else {'para_id':para_id}
    for key in ('page','section_id','para_id','bbox'):
        if key in e.get('location', {}) and e['location'][key] != location.get(key):
            errors.append(problem('insufficient', 'location_mismatch:' + key))
    for key in ('figure_or_table_id','row','column','caption_id'):
        if e.get('location', {}).get(key) is not None: location[key] = e['location'][key]
    e['location'] = location
    if location.get('figure_or_table_id'):
        if not (location.get('caption_id') or (location.get('row') is not None and location.get('column') is not None)):
            errors.append(problem('insufficient', 'Figure/table evidence needs row+column or exact caption identifier'))
        if not e.get('figure_locator_review'):
            errors.append(problem('insufficient', 'Figure/table locator must be verified against supplied material'))
    roles = e.get('role_surfaces', {}); covered = []
    for role in ('subject','predicate','object'):
        values = roles.get(role, [])
        if isinstance(values, str): values = [values]
        roles[role] = values
        if values and all(isinstance(v,str) and surface_in(v, quote) for v in values): covered.append(role)
    if set(covered) != {'subject','predicate','object'}: errors.append(problem('insufficient', 'Missing role surfaces: ' + ','.join(sorted({'subject','predicate','object'}-set(covered)))))
    # Surface bindings must actually name the chosen entity (or an explicitly resolved alias).
    for role, ents in [('subject',[a['subject']]), ('object',objects(a))]:
        for ent in ents:
            labels = [ent['label'], *ent.get('aliases', [])]
            if not any(any(normalize(v)==normalize(label) for label in labels) for v in roles.get(role, [])):
                errors.append(problem('subject_ambiguous' if role=='subject' else 'insufficient', role + ' surface has no matching entity label/alias'))
    required_surfaces = [v for values in roles.values() for v in values]
    for key in a['qualifiers']:
        vals = e.get('qualifier_surfaces', {}).get(key, [])
        if isinstance(vals, str): vals = [vals]
        if not vals or not all(surface_in(v, quote) for v in vals):
            errors.append(problem('overbroad', 'Unanchored qualifier: ' + key))
        required_surfaces.extend(vals)
    scope = list(dict.fromkeys(SCOPE.findall(text)))
    qualifier_text = dumps(a['qualifiers'])
    for cue in scope:
        if not surface_in(cue, quote) or not surface_in(cue, qualifier_text):
            errors.append(problem('overbroad', 'Paragraph scope requires review/preservation: ' + cue))
    required_surfaces.extend(SCOPE.findall(quote))
    required_surfaces.extend(m.group(0) for m in NEGATION.finditer(quote))
    clauses = [x.strip() for x in re.split(r'(?<=[.;。；!?！？])\s*|\s+(?:and|while|therefore|because)\s+|[，,](?:且|而|因此)', quote) if x.strip()]
    removable = []
    if len(clauses)>1:
        for i in range(len(clauses)):
            remainder = ' '.join(c for j,c in enumerate(clauses) if i!=j)
            if required_surfaces and all(surface_in(v, remainder) for v in required_surfaces): removable.append(i)
    review = e.get('semantic_review', {})
    review_fields = ('atomic','entailed','direction_checked','scope_preserved','minimal')
    semantic = all(review.get(k) is True for k in review_fields) and bool(review.get('basis'))
    if not semantic: errors.append(problem('insufficient', 'Semantic review incomplete/failed: atomic, entailment, direction, scope, minimality and basis required'))
    if removable: errors.append(problem('insufficient', 'nonminimal: removable clause indices ' + str(removable)))
    relation = a['predicate']['relation']; vocabulary = cv['relations'].get(relation, {})
    cues = vocabulary.get('cues', [])
    if not cues or not any(surface_in(c, quote.casefold()) for c in [x.casefold() for x in cues]):
        errors.append(problem('relation_error', 'No controlled relation cue; supply a documented vocabulary mapping'))
    pred_surfaces = roles.get('predicate', [])
    # Negation detection is conservative; indirect evidence needs explicit inference review.
    local_neg = any(NEGATION.search(quote[max(0,quote.find(p)-18):quote.find(p)+len(p)+5]) for p in pred_surfaces if p in quote)
    if local_neg and a['predicate']['polarity']=='positive': errors.append(problem('conflict', 'Negation near relation contradicts positive polarity; retain and inspect scope'))
    if a['predicate']['polarity']=='negative' and not NEGATION.search(quote) and e.get('evidence_type')!='indirect':
        errors.append(problem('relation_error', 'Negative assertion without explicit negative evidence cue'))
    voice = e.get('voice')
    if all(roles.get(k) for k in ('subject','predicate','object')):
        positions = {k:quote.find(roles[k][0]) for k in ('subject','predicate','object')}
        if voice=='active' and not positions['subject'] <= positions['predicate'] <= positions['object']:
            errors.append(problem('relation_error', 'Active voice surface order contradicts subject-to-object direction'))
        if voice=='passive' and not positions['object'] <= positions['predicate'] <= positions['subject']:
            errors.append(problem('relation_error', 'Passive voice needs object–predicate–agent order'))
    if voice not in ('active','passive','nominal','symmetric'): errors.append(problem('relation_error', 'Unreviewed grammatical voice'))
    if e.get('evidence_type') not in ('direct','indirect'): errors.append(problem('insufficient', 'Invalid evidence_type'))
    if e.get('evidence_type')=='indirect' and not e.get('rationale'): errors.append(problem('insufficient', 'Indirect inference requires explicit chain and premises'))
    if a['assertion_type']=='direct_evidence' and e.get('evidence_type')=='indirect': errors.append(problem('insufficient', 'Inferred claim mislabeled direct'))
    if source_id not in sources: errors.append(problem('missing_source','Unknown source_id'))
    e['span_check'] = {'roles_covered':covered, 'verbatim':verbatim, 'minimal':bool(verbatim and not removable and semantic),
                       'clause_count':len(clauses),'removable_clause_indices':removable,
                       'semantic_review':'model_checked' if semantic else 'pending',
                       'normalization':'NFC, whitespace, soft-hyphen and line-break hyphenation only'}
    e['normalized_span'] = {'start':text.find(quote),'end':text.find(quote)+len(quote)} if verbatim else None
    e['quote'] = ev.get('quote','')
    e['extraction_method'] = sources.get(source_id,{}).get('extraction_method','not_reported')
    return e, errors


def process(draft, paragraphs, inventory, cv):
    """Return immutable content IDs, merged evidence, explicit QC and conflict links."""
    sources = {s['source_id']:copy.deepcopy(s) for s in inventory.get('sources',[])}
    for meta in draft.get('sources',[]):
        if meta.get('source_id') not in sources: raise ValueError('Metadata source_id not present in inventory')
        sources[meta['source_id']].update({k:v for k,v in meta.items() if k not in ('path','sha256','extraction_method')})
    for source in sources.values():
        meta = source.pop('metadata', {})
        for k,v in meta.items(): source.setdefault(k,v)
        source['paper_id'] = source.get('paper_id') or 'urn:paper:sha256:' + source['sha256']
        for field in ('title','authors','year','venue','identifiers','version'): source.setdefault(field, [] if field in ('authors','identifiers') else 'not_reported')
    para_index = {(p['source_id'],p['para_id']):p for p in paragraphs}
    groups = {}; raw_count = 0; changes = []; key_map = {}
    # A stable representative prevents duplicate input order from changing content IDs.
    for item in sorted(draft.get('assertions',[]),key=dumps):
        raw_count += 1
        a = copy.deepcopy(item)
        a['subject'] = entity(a['subject'])
        a['object'] = sorted([entity(x) for x in a['object']],key=lambda x:x['id']) if isinstance(a['object'],list) else entity(a['object'])
        a.setdefault('qualifiers', {}); a.setdefault('assertion_type','direct_evidence')
        a.setdefault('falsification_test',''); a.setdefault('confidence',{'level':'low','basis':'not_reported'})
        a.setdefault('claim_text','')
        p = a['predicate']; p.setdefault('direction','subject_to_object'); p['cv_version']=cv['version']
        if p.get('polarity') not in ('positive','negative','uncertain'): raise ValueError('Invalid polarity')
        errors = []
        if p['relation'] not in cv['relations']: errors.append(problem('relation_error','Relation not in controlled vocabulary'))
        elif p['direction'] != cv['relations'][p['relation']]['direction']: errors.append(problem('relation_error','Direction differs from vocabulary'))
        if PRONOUN.fullmatch(a['subject']['label']): errors.append(problem('subject_ambiguous','Unresolved pronoun or study/author as scientific subject'))
        if not a['falsification_test']: errors.append(problem('overbroad','Missing falsifying observation; not_assertable pending review'))
        if not a['claim_text']: errors.append(problem('overbroad','Missing atomic claim text'))
        if re.search(r'\b(?:therefore|while)\b|因此|从而',a['claim_text'],re.I): errors.append(problem('overbroad','Possible compound claim; split independent clauses'))
        if re.search(r'\band\b.{0,60}\b(?:inhibits?|increases?|decreases?|causes?|reduces?|raises?)\b|且.{0,30}(?:增加|降低|导致|抑制)',a['claim_text'],re.I):
            errors.append(problem('overbroad','Conjunction introduces another relation; split independent predicates'))
        if UNIVERSAL.search(a['claim_text']) and not a['qualifiers']: errors.append(problem('overbroad','Unqualified universal quantifier'))
        evidence = []
        for raw_ev in a.pop('evidence',[]):
            ev, issues = check_evidence(a,raw_ev,para_index,sources,cv)
            evidence.append(ev); errors.extend(issues)
            s = sources.get(ev.get('source_id'),{})
            for field in ('paper_id','title','authors','year','version','identifiers'):
                if not s.get(field) or s[field]=='not_reported': errors.append(problem('missing_source','Missing source field: '+field))
        if not evidence: errors.append(problem('insufficient','No supporting evidence'))
        key = claim_key(a)
        oldkey = a.pop('key', 'draft-'+str(raw_count))
        if oldkey in key_map: raise ValueError('Duplicate draft key: '+oldkey)
        key_map[oldkey] = key
        a.pop('assert_id',None); a.pop('np_uri',None)
        if key not in groups: groups[key]={'assertion':a,'evidence':[], 'issues':[]}
        else:
            retained=groups[key]['assertion']
            merge_entities(retained['subject'],a['subject'])
            for old,new in zip(objects(retained),objects(a)): merge_entities(old,new)
            if retained['subject']['type']!=a['subject']['type'] or any(x['type']!=y['type'] for x,y in zip(objects(retained),objects(a))):
                errors.append(problem('subject_ambiguous','Identical entity ID has incompatible entity types'))
            changes.append({'action':'merge_exact_duplicate','draft_key':oldkey,'reason':'Same entities, relation, direction, polarity and qualifiers; all evidence and aliases retained'})
        groups[key]['evidence'].extend(evidence); groups[key]['issues'].extend(errors)
    assertions=[]; evidences=[]; qcs=[]; id_map={}; by_unsigned={}
    for key,group in sorted(groups.items()):
        a=group['assertion']
        def evidence_content(e):
            return {k:e.get(k) for k in ('source_id','para_id','quote','location','evidence_type','rationale')}
        unique = {}
        for e in sorted(group['evidence'],key=dumps):
            unique.setdefault(dumps(evidence_content(e)),e)
        evs = [unique[k] for k in sorted(unique)]
        factual = {k:a[k] for k in ('subject','predicate','object','qualifiers','assertion_type')}
        identity_evidence=[]
        for e in evs:
            s=sources.get(e.get('source_id'),{})
            identity_evidence.append(provenance_identity(e,s))
        uri='urn:np:sha256:'+digest({'assertion':factual,'provenance':identity_evidence})
        a['np_uri']=uri; a['assert_id']=uri+'#a1'; a['evidence_ids']=[]; a['links']=[]
        a['identity_payload']={'assertion':factual,'provenance':identity_evidence}
        id_map[key]=a['assert_id']
        for i,e in enumerate(evs,1):
            e['evidence_id']=uri+'#ev'+str(i); e['assert_id']=a['assert_id']
            s=sources.get(e.get('source_id'),{})
            e['paper_id']=s.get('paper_id','not_reported'); e['paper_version']=s.get('version','not_reported')
            a['evidence_ids'].append(e['evidence_id']); evidences.append(e)
        issues=list({dumps(x):x for x in group['issues']}.values())
        qcs.append({'assert_id':a['assert_id'],'issues':issues})
        assertions.append(a); by_unsigned.setdefault(claim_key(a,False),[]).append(a)
    qcmap={q['assert_id']:q for q in qcs}
    for same in by_unsigned.values():
        for a in same:
            for b in same:
                if {a['predicate']['polarity'],b['predicate']['polarity']}=={'positive','negative'}:
                    a['links'].append({'relation':'conflicts_with','target':b['assert_id']})
                    qcmap[a['assert_id']]['issues'].append(problem('conflict','Opposite polarity retained: '+b['assert_id']))
    for link in draft.get('links',[]):
        if link.get('relation') not in ('causes','specializes','generalized_by'): raise ValueError('Invalid claim-level link')
        if not link.get('basis'): raise ValueError('Claim-level link needs evidence basis')
        source=id_map[key_map[link['from']]]; target=id_map[key_map[link['to']]]
        next(a for a in assertions if a['assert_id']==source)['links'].append({'relation':link['relation'],'target':target,'basis':link['basis']})
    for q in qcs:
        q['issues']=list({dumps(x):x for x in q['issues']}.values()); q['passed']=not q['issues']
    counts={cat:sum(any(i['category']==cat for i in q['issues']) for q in qcs) for cat in CATEGORIES}
    total=len(assertions); passed=sum(q['passed'] for q in qcs)
    metrics={'assertion_count':total,'input_assertion_count':raw_count,'passed':passed,'pass_rate':passed/total if total else None,
             'evidence_binding_rate':sum(bool(a['evidence_ids']) for a in assertions)/total if total else None,
             'verbatim_rate':sum(e['span_check']['verbatim'] for e in evidences)/len(evidences) if evidences else None,
             'role_coverage_rate':sum(len(e['span_check']['roles_covered'])==3 for e in evidences)/len(evidences) if evidences else None,
             'counts':counts,'scope':'Mechanical checks plus explicit model semantic review; no official benchmark score'}
    return {'assertions':assertions,'evidence':evidences,'publication_info':{'extractor_version':VERSION,'sources':list(sources.values())},
            'qc':{'metrics':metrics,'items':qcs},'change_records':changes}
