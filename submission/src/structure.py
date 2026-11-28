"""Conservative structure labels over lossless, geometrically ordered PDF lines."""
import collections
import re
import statistics
from layout import analyze_layout, group_paragraphs


def compact(text):
    return ''.join(c for c in text if not c.isspace())


def inside(box, area, overlap=0.65):
    width = max(0, min(box[2], area[2]) - max(box[0], area[0]))
    height = max(0, min(box[3], area[3]) - max(box[1], area[1]))
    return width * height / max(1, (box[2] - box[0]) * (box[3] - box[1])) >= overlap


def edge_key(text):
    return re.sub(r'\d+', '#', ' '.join(text.lower().split()))


def classify(text, size, body_size, first_page, box, height, repeated, in_table, bold=False):
    stripped = text.strip()
    if repeated or (re.fullmatch(r'[-–—]?\s*\d+\s*[-–—]?', stripped) and (box[1] < .08*height or box[3] > .90*height)):
        return ('header' if box[1] < height / 2 else 'footer'), {}
    if in_table: return 'table_text', {'structure_source': 'detected_table_geometry'}
    caption = re.match(r'^(Figure|Fig\.?|Table|图|表)\s*([\dA-Z]+[a-z]?)\b[.:：\s-]*', stripped, re.I)
    if caption: return 'caption', {'label': caption.group(0).strip(), 'caption_type': 'table' if caption.group(1).lower() in ('table', '表') else 'figure'}
    special = {'abstract': 'abstract_heading', '摘要': 'abstract_heading', 'references': 'references_heading',
               'bibliography': 'references_heading', '参考文献': 'references_heading', 'acknowledgments': 'acknowledgments_heading',
               'acknowledgements': 'acknowledgments_heading', '致谢': 'acknowledgments_heading'}
    normalized = stripped.lower().rstrip(':：.')
    if normalized in special: return special[normalized], {'level': 1, 'heading_number': None}
    if normalized in ('introduction','background','methods','materials and methods','results','discussion','conclusion','conclusions','limitations','引言','方法','结果','讨论','结论'):
        return 'section_heading', {'level':1,'heading_number':None,'label_confidence':'conventional_heading_label'}
    numbered = re.match(r'^(\d+(?:\.\d+)*\.?|[IVX]+\.|Appendix\s+[A-Z]|附录\s*\w*)\s+([^\n]+)', stripped)
    if (numbered and len(stripped) < 120 and len(stripped.split()) < 16
            and (bold or size > body_size*1.08 or re.match(r'Appendix|附录',stripped,re.I))
            and not re.match(r'^\d{3,}|^\d+\s*[=+−-]', stripped)):
        n = numbered.group(1)
        return 'section_heading', {'level': n.rstrip('.').count('.') + 1, 'heading_number': n,
                                   'label_confidence': 'heuristic'}
    if first_page and size > body_size * 1.24 and box[1] < .35 * height:
        return 'title', {'label_confidence': 'font_size_and_position'}
    if re.search(r'\([A-Za-z]?\d+[a-z]?\)\s*$', stripped) and (re.search(r'[=∑∫∂√±∝≤≥]', stripped) or len(stripped) < 90):
        return 'equation', {'number': re.search(r'\(([^()]+)\)\s*$', stripped).group(1)}
    if re.search(r'[=∑∫∂√±∝≤≥]', stripped) and len(stripped) < 180 and sum(c.isalpha() for c in stripped) < len(stripped)*.65:
        return 'equation', {'number': None, 'label_confidence': 'heuristic'}
    if box[1] > .76*height and size < body_size*.86 and re.match(r'^(?:\d+|[*†‡])\s*\S', stripped):
        return 'footnote', {'label_confidence': 'position_size_marker'}
    if first_page and box[1] < .42*height and re.search(r'\b(university|institute|department|laborator|school of|college|@)\w*|大学|研究所|学院', stripped, re.I):
        return 'affiliation', {'label_confidence': 'lexical_and_position'}
    return 'paragraph', {}


def build_document(document, document_id):
    pages = document.get('pages', [])
    repeated = collections.defaultdict(set)
    for p in pages:
        for line in p.get('lines', []):
            box = line['bbox']
            if box[1] < .075*p['height'] or box[3] > .93*p['height']:
                repeated[edge_key(line['text'])].add(p['page'])
    repeated = {k for k,v in repeated.items() if len(v) >= 2}
    sizes = [float(l.get('font_size') or 10) for p in pages for l in p.get('lines', []) if len(l.get('text','')) > 30]
    body_size = statistics.median(sizes) if sizes else 10
    blocks, tables, figures, page_summaries, coverage = [], [], [], [], []
    section_stack = []
    section_mode = None
    abstract_seen = False
    for p in pages:
        if p.get('width',0)<=0 or p.get('height',0)<=0:
            page_summaries.append({'page':p['page'],'width':p.get('width',0),'height':p.get('height',0),
                'columns':None,'gutters':[],'layout_diagnostics':{'skipped':True},'has_text_layer':False,
                'ocr_used':False,'printed_page':None,'issues':p.get('issues',[])+[{'kind':'unreadable_page',
                'reason':'Missing valid page geometry; other physical pages are preserved'}]})
            continue
        prepared = []
        for original in p.get('lines', []):
            line = dict(original)
            kind, attributes = classify(line['text'], float(line.get('font_size') or body_size), body_size,
                                         p['page']==1, line['bbox'], p['height'],
                                         edge_key(line['text']) in repeated,
                                         any(inside(line['bbox'], t['bbox']) for t in p.get('tables', [])),
                                         any(re.search(r'bold|demi|black',s.get('font') or '',re.I) for s in line.get('spans',[])))
            line.update(kind=kind, attributes=attributes)
            prepared.append(line)
        margins = [l for l in prepared if l['kind'] in ('header','footer','footnote')]
        body = [l for l in prepared if l['kind'] not in ('header','footer','footnote')]
        try: layout = analyze_layout(body, p['width'], p['height'])
        except Exception as exc:
            p.setdefault('issues',[]).append({'kind':'layout_unresolved','reason':str(exc)})
            layout={'lines':[{**l,'column':None,'band':0} for l in body],'columns':1,'gutters':[],
                    'diagnostics':{'fallback':'original extraction order; requires manual review'}}
        ordered = layout['lines']
        # Prevent the generic grouping routine from joining a heading or table row into prose.
        groups = []
        run = []
        def flush():
            if run:
                groups.extend(group_paragraphs(run)); run.clear()
        for line in ordered:
            if line['kind'] != 'paragraph' or re.match(r'^\[\d+\]\s', line['text']):
                flush(); groups.append({'text': line['text'], 'bbox': line['bbox'], 'lines': [line],
                                        'column': line.get('column'), 'band': line.get('band')})
            else:
                if run and run[-1]['kind'] != line['kind']: flush()
                run.append(line)
        flush()
        for line in margins:
            groups.append({'text':line['text'],'bbox':line['bbox'],'lines':[line],'column':None,'band':None})
        page_blocks = []
        for index, group in enumerate(groups, 1):
            original_lines = group.get('lines', [])
            first = original_lines[0] if original_lines else {}
            kind = first.get('kind', 'paragraph')
            attributes = first.get('attributes', {})
            if section_mode=='reference' and kind=='section_heading' and re.match(r'^\d+[.)]?\s',group['text']):
                kind='reference';attributes={}
            b = {'document_id': document_id, 'page': p['page'], 'block_id': f'{document_id}-p{p["page"]:04d}-b{index:04d}',
                 'bbox': [round(float(x),3) for x in group['bbox']], 'text': group['text'], 'kind':kind,
                 'column': group.get('column'), 'band':group.get('band'), 'order':len(blocks)+len(page_blocks),
                 'spans': [s for l in original_lines for s in l.get('spans', [])],
                 'line_bboxes': [l['bbox'] for l in original_lines], 'ocr_used':p.get('ocr_used',False), **attributes}
            if (b['bbox'][0]>=b['bbox'][2] or b['bbox'][1]>=b['bbox'][3]
                    or b['bbox'][0]<-1 or b['bbox'][1]<-1 or b['bbox'][2]>p['width']+1 or b['bbox'][3]>p['height']+1):
                b['original_bbox']=b['bbox']; b['bbox']=[0,0,p['width'],p['height']]
                b['bbox_precision']='physical_page_only'; b['unreadable']=True
                b['unreadable_reason']='Invalid extracted glyph extent; only physical-page anchor is reliable'
            if kind == 'abstract_heading': section_mode='abstract'; abstract_seen=True
            elif kind == 'references_heading': section_mode='reference'; section_stack=[]
            elif kind == 'acknowledgments_heading': section_mode='acknowledgment'; section_stack=[]
            elif kind == 'section_heading':
                section_mode='appendix' if re.match(r'Appendix|附录', b['text'], re.I) else None
                level=b['level']
                while section_stack and section_stack[-1]['level'] >= level: section_stack.pop()
                b['parent_id']=section_stack[-1]['block_id'] if section_stack else None
                section_stack.append(b)
            elif kind == 'paragraph' and section_mode: b['kind']=section_mode
            if b['kind']=='paragraph' and not abstract_seen and p['page']==1 and b['bbox'][1]<p['height']*.35:
                b['kind']='front_matter'; b['label_confidence']='unresolved_author_or_front_matter'
            if section_stack and b['kind'] not in ('section_heading','header','footer','footnote'): b['section_id']=section_stack[-1]['block_id']
            if '\ufffd' in b['text'] or re.search(r'\(cid:\d+\)|[\ue000-\uf8ff]', b['text']):
                b['unreadable']=True
                b['unreadable_reason']='Replacement character, unmapped CID, or private-use glyph; inspect source crop'
                b['suspect_fonts']=sorted({s.get('font') or 'unknown' for s in b['spans']})
            page_blocks.append(b)
        blocks.extend(page_blocks)
        used_captions=set()
        for index, table in enumerate(p.get('tables', []),1):
            t={**table,'document_id':document_id,'page':p['page'],'block_id':f'{document_id}-p{p["page"]:04d}-t{index:03d}'}
            t['source_blocks']=[b['block_id'] for b in page_blocks if b['kind']=='table_text' and inside(b['bbox'], t['bbox'])]
            captions=[b for b in page_blocks if b['kind']=='caption' and b.get('caption_type')=='table'
                      and b['block_id'] not in used_captions and min(b['bbox'][2],t['bbox'][2])>max(b['bbox'][0],t['bbox'][0])]
            if captions:
                near=min(captions,key=lambda b:min(abs(b['bbox'][3]-t['bbox'][1]),abs(b['bbox'][1]-t['bbox'][3])))
                if min(abs(near['bbox'][3]-t['bbox'][1]),abs(near['bbox'][1]-t['bbox'][3]))<90:
                    t['caption_block_id']=near['block_id']; t['caption']=near['text']
                    used_captions.add(near['block_id'])
            tables.append(t)
        for index, img in enumerate(p.get('images', []),1):
            figures.append({**img,'document_id':document_id,'page':p['page'],'block_id':f'{document_id}-p{p["page"]:04d}-i{index:03d}',
                            'kind':'image_region','interpretation':'Source image location; no plot redrawing or scientific inference'})
        native=p.get('native_text_count',len(compact(p.get('raw_native_text',p.get('raw_text','')))))
        raw=len(compact(p.get('raw_text','')))
        extracted=sum(len(compact(b['text'])) for b in page_blocks)
        native_extracted=sum(len(compact(l['text'])) for l in p.get('lines',[]) if l.get('source')!='ocr')
        difference=abs(native_extracted-native)/max(native,1)
        coverage.append({'document_id':document_id,'page':p['page'],'text_layer_nonspace_chars':native,
                         'recognized_nonspace_chars':raw,
                         'native_extracted_nonspace_chars':native_extracted,
                         'grouping_retention_difference':round(abs(extracted-raw)/max(raw,1),6),
                         'extracted_nonspace_chars':extracted,'relative_difference':round(difference,6),
                         'ocr_used':p.get('ocr_used',False), 'passes_2pct':difference<=.02 and abs(extracted-raw)/max(raw,1)<=.02,
                         'explanation':('OCR characters are not comparable to a missing text layer' if p.get('ocr_used') else
                                        'Exact non-whitespace glyph accounting' if difference==0 else
                                        'Extraction/text-layer discrepancy; inspect raw-text and block records')})
        printed=[b['text'].strip() for b in page_blocks if b['kind'] in ('header','footer') and re.fullmatch(r'\d+',b['text'].strip())]
        page_summaries.append({'page':p['page'],'width':p['width'],'height':p['height'],'columns':layout['columns'],
                               'gutters':layout.get('gutters',[]),'layout_diagnostics':layout.get('diagnostics',{}),
                               'has_text_layer':native>0,'ocr_used':p.get('ocr_used',False),'printed_page':printed[0] if printed else None,
                               'issues':p.get('issues',[])})
    prose=[b for b in blocks if b['kind'] in ('paragraph','abstract','appendix','reference')]
    for previous, current in zip(prose,prose[1:]):
        boundary=previous['page']!=current['page'] or previous['column']!=current['column']
        same_section=previous.get('section_id')==current.get('section_id') and previous['kind']==current['kind']
        text=previous['text'].rstrip(); new=current['text'].lstrip()
        if boundary and same_section and text and new and not re.search(r'[.!?。！？:;]$', text) and (new[0].islower() or text.endswith('-')):
            # Retain distinct blocks: continuation is a link, never destructive concatenation.
            current['continue_of']=previous['block_id']
            current['continuation_basis']='Column/page transition; open ending and lowercase/hyphen continuation'
            current['continuation_confidence']='heuristic'
    for previous,current in zip(tables,tables[1:]):
        if current['page']==previous['page']+1 and re.search(r'continued|续表',current.get('caption',''),re.I):
            if current.get('rows') and previous.get('rows') and len(current['rows'][0])==len(previous['rows'][0]):
                current['continue_of']=previous['block_id']; current['continuation_basis']='Explicit continued caption and compatible column count'
    return {'document_id':document_id,'blocks':blocks,'tables':tables,'figures':figures,'pages':page_summaries,'coverage':coverage}
