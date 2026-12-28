"""Document import. No macros, scripts, external references or remote assets."""
import re, zipfile, posixpath, threading
import xml.etree.ElementTree as ET
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import unquote
from collections import Counter

PDF_LOCK=threading.RLock()

EXT={'.pdf','.epub','.fb2','.fb2.zip','.md','.txt','.markdown','.rst'}
def suffix(p):
    return '.fb2.zip' if p.name.lower().endswith('.fb2.zip') else p.suffix.lower()

def decode(raw):
    for encoding in ['utf-8-sig','utf-16','cp1251']:
        try:
            if encoding=='utf-16' and not raw.startswith((b'\xff\xfe',b'\xfe\xff')): continue
            return raw.decode(encoding).replace('\x00','')
        except UnicodeError: pass
    return raw.decode('utf-8','replace')

def xml(raw):
    if re.search(br'<!ENTITY\s',raw.replace(b'\x00',b''),re.I):
        raise ValueError('XML с объявлениями сущностей пропущен')
    return ET.fromstring(raw)

def tag(node):
    return node.tag.rsplit('}',1)[-1]

def zipread(z,name,limit=24<<20):
    if z.getinfo(name).file_size>limit: raise ValueError('Раздел архива слишком большой')
    return z.read(name)

class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.skip=0; self.heading=False; self.title=''
    def handle_starttag(self,t,a):
        if t in ('style','script','head','svg','nav'): self.skip+=1
        if self.skip: return
        if t in ('h1','h2','h3','h4','p','li','br','div','tr','pre','blockquote'): self.parts.append('\n')
        if t in ('h1','h2','h3') and not self.title: self.heading=True
    def handle_endtag(self,t):
        if t in ('style','script','head','svg','nav'): self.skip=max(0,self.skip-1)
        if t in ('h1','h2','h3'): self.heading=False; self.parts.append('\n')
    def handle_data(self,s):
        if self.skip:return
        if self.heading:self.title+=s
        self.parts.append(s)

def epub(path):
    with zipfile.ZipFile(path) as z:
        if sum(f.file_size for f in z.infolist())>600<<20: raise ValueError('Архив слишком большой')
        c=xml(zipread(z,'META-INF/container.xml'))
        opf=next(a.get('full-path') for a in c.iter() if tag(a)=='rootfile')
        root=xml(zipread(z,opf))
        manifest={a.get('id'):a.get('href','') for a in root.iter() if tag(a)=='item'}
        spine=[manifest[x.get('idref')] for x in root.iter() if tag(x)=='itemref' and x.get('idref') in manifest]
        for i,href in enumerate(spine,1):
            name=posixpath.normpath(posixpath.join(posixpath.dirname(opf),unquote(href.split('#')[0])))
            if not name.lower().endswith(('.xhtml','.htm','.html','.xml')): continue
            parser=HTMLText(); parser.feed(decode(zipread(z,name))); parser.close()
            title=' '.join(parser.title.split())[:130] or Path(name).stem
            yield 'Раздел %s · %s'%(i,title),'\n'.join(' '.join(t.split()) for t in ''.join(parser.parts).splitlines()),0

def fb2(path):
    if suffix(path)=='.fb2.zip':
        with zipfile.ZipFile(path) as z:
            files=[f for f in z.namelist() if f.lower().endswith('.fb2')]
            if len(files)!=1: raise ValueError('В архиве должен быть один FB2')
            raw=zipread(z,files[0],80<<20)
    else:raw=path.read_bytes()
    root=xml(raw); idx=0
    for body in root:
        if tag(body)!='body':continue
        for sec in body.iter():
            if tag(sec) not in ('section','body'):continue
            title=next((' '.join(x.itertext()) for x in sec if tag(x)=='title'),'')
            texts=[''.join(x.itertext()) for x in sec if tag(x) in ('p','v','subtitle','epigraph','cite','poem','table','text-author')]
            if not texts:continue
            idx+=1
            yield 'Раздел %s'%idx+(' · '+title[:120] if title else ''),'\n'.join(texts),0

def plain(path):
    raw=decode(path.read_bytes()); md=suffix(path) in ('.md','.markdown')
    lines=[]; label='Строка 1'; code=False
    for i,line in enumerate(raw.splitlines(),1):
        if md and line.lstrip().startswith(('~~~','\x60\x60\x60')): code=not code
        h=re.match(r'^\s{0,3}#{1,6}\s+(.+)$',line) if md and not code else None
        if h and lines and all(not t.strip() or t.lstrip().startswith('#') for t in lines):
            label=label.split(' · ')[0]+(' · '+h[1].strip()[:135])
        elif h or (len(lines)>=26 and not code and not line.strip()) or len(lines)>=65:
            if lines: yield label,'\n'.join(lines),0
            lines=[];label=('Строка %s'%i)+(' · '+h[1].strip()[:135] if h else '')
        lines.append(line)
    if lines:yield label,'\n'.join(lines),0

def gpu_ocr_available():
    from importlib.util import find_spec
    base = Path(__file__).parent / "models"
    return all((base/name).is_file() for name in ("en5.onnx","cyr5.onnx","det.onnx")) and find_spec("onnxruntime") is not None

def pdf(path,ocr,progress,stats,*,cached_page=None):
    import pypdfium2 as pdfium
    if ocr and not gpu_ocr_available():
        raise ValueError("Для OCR нужны локальные модели и ONNX Runtime GPU")
    with PDF_LOCK:
        doc=pdfium.PdfDocument(str(path))
        total=len(doc)
    try:
        # Identify very frequent lines in the headers and footers of text PDFs.
        head=Counter()
        def extract(i,read_scan):
            with PDF_LOCK:
                page=doc[i]
                try:
                    tp=page.get_textpage()
                    try:s=tp.get_text_bounded().replace('\r','').strip()
                    finally:tp.close()
                    if read_scan and len(re.findall(r'[a-zа-яё]',s,re.I))<35:
                        if ocr:
                            if cached_page is None:
                                from scan_gpu import recognize
                                candidate=recognize(path,page,i+1)
                            else:
                                candidate=cached_page(i+1)
                            if len(candidate)>len(s):s=candidate; stats['ocr']+=1
                        if len(re.findall(r'[a-zа-яё]',s,re.I))<35:stats['thin']+=1
                    return s
                finally:page.close()
        if total>=6:
            for i in range(min(total,24)):
                s=extract(i,False).splitlines()
                head.update(set(re.sub(r'\d+','#',line.strip()) for line in (s[:2]+s[-2:]) if len(line)<115))
        repeats={k for k,v in head.items() if v>=max(4,min(total,24)*.55)}
        for i in range(total):
            progress(i+1,total)
            content=extract(i,True)
            rows=content.splitlines()
            body='\n'.join(l for j,l in enumerate(rows) if not ((j<2 or j>=len(rows)-2) and re.sub(r'\d+','#',l.strip()) in repeats))
            yield 'Стр. '+str(i+1),body.strip(),i+1
    finally:
        with PDF_LOCK:
            doc.close()

def read(path,ocr,progress,stats):
    ext=suffix(path)
    if ext=='.pdf':return pdf(path,ocr,progress,stats)
    if ext=='.epub':return epub(path)
    if ext.startswith('.fb2'):return fb2(path)
    if path.stat().st_size>64<<20:raise ValueError('Текстовый файл больше 64 МБ')
    return plain(path)

def split(content):
    for start, end in split_offsets(content):
        yield content[start:end]


def split_offsets(content):
    # No chunk spans PDF pages or named sections. Keep exact text for citations.
    base=len(content)-len(content.lstrip())
    s=content.strip()
    start=0
    while start<len(s):
        end=min(len(s),start+1180)
        if end<len(s):
            choices=[m.end() for m in re.finditer(r'\n|[.!?]\s',s[start+610:end])]
            if choices:end=start+610+choices[-1]
            elif ' ' in s[start+650:end]:end=s.rfind(' ',start+650,end)
        part=s[start:end].strip()
        if part:
            left=base+start+len(s[start:end])-len(s[start:end].lstrip())
            yield left,left+len(part)
        if end==len(s):break
        j=s.find(' ',end-145,end)
        start=j+1 if j>=0 else end-110
