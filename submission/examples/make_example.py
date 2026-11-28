"""Create a labeled minimal example PDF using only the Python standard library."""
import json
import sys
from pathlib import Path


def main():
    root=Path(sys.argv[1] if len(sys.argv)>1 else 'example');root.mkdir(parents=True,exist_ok=True)
    commands=['BT /F1 18 Tf 40 740 Td (Example title) Tj ET']
    for column,x in enumerate((40,320)):
        for row in range(12):
            text=f'Example column {column+1}, line {row+1}: source evidence.'
            commands.append(f'BT /F1 10 Tf {x} {690-row*18} Td ({text}) Tj ET')
    stream='\n'.join(commands).encode('ascii')
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    data=bytearray(b'%PDF-1.4\n');offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(data));data.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref=len(data);data.extend(f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:data.extend(f'{offset:010d} 00000 n \n'.encode())
    data.extend(f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    (root/'example.pdf').write_bytes(data)
    case={'case_id':'example-columns','materials':[{'path':'example.pdf'}],
          'output_contract':{'required_fields':['case_id','blocks','status','evidence','uncertainty','change_records']}}
    (root/'case.json').write_text(json.dumps(case,indent=2)+'\n',encoding='utf-8')
    (root/'task.md').write_text('EXAMPLE ONLY. Parse the generated two-column document, preserving physical order and evidence anchors.\n',encoding='utf-8')
    print(root/'case.json')


if __name__=='__main__':main()
