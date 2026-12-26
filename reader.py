"""Local reading editions and per-book reading state."""
import base64
from bisect import bisect_right
from functools import lru_cache
import io
import posixpath
import re
from urllib.parse import unquote
from zipfile import ZipFile

import engine
import readers
import reader_ocr

PAGE_SIZE = 2400
THEMES = {"paper", "dark", "light"}
LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
CHAPTER = re.compile(
    r"^(?:(?:часть|глава|раздел|подраздел|chapter|part|section)\s+(?:[\divxlcdm]+|[а-яa-z]+)(?:\b|[.:])"
    r"|(?:[1-9]\d*(?:\.\d+)+|[1-9]\d*[.)])\s+\S|введение$|заключение$|предисловие$|эпилог$|пролог$)",
    re.I,
)


def integer(value, low=0, high=2**53-1):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Недопустимый номер или позиция в книге.")
    return value


def string(value, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"Недопустимый текст (до {limit} символов).")
    return value


@lru_cache(maxsize=24)
def fingerprint(path, stamp):
    return engine.digest(path, cancellable=False)


def recovery_pipeline(gpu,cpu):
    return f"2:{int(gpu)}:{cpu!r}"


def book_path(data):
    book = integer(data.get("id"), 1)
    signature = string(data.get("signature"), 200, True)
    with engine.database() as con:
        row = con.execute("SELECT path FROM books WHERE id=? AND signature=?", (book, signature)).fetchone()
    if not row:
        raise ValueError("Книга изменилась или недоступна. Обновите библиотеку.")
    root = engine.BOOKS.resolve()
    path = (root / row["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file() or readers.suffix(path) not in readers.EXT:
        raise ValueError("Файл книги недоступен.")
    stat = path.stat()
    key = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
    if fingerprint(path, key) != signature:
        raise ValueError("Файл книги изменился. Обновите библиотеку.")
    return book, signature, path


def entry(title, depth, page, offset=0):
    return {"title": title.strip()[:180], "depth": max(0, min(depth, 8)), "page": page, "offset": offset}


def heading_level(line):
    if not 3 <= len(line) <= 135:
        return None
    if line.endswith(("?", "!", ";")) or re.search(r"\.{3,}|\s{2,}\d+$", line):
        return None
    upper_heading = (line.isupper() and 2 <= len(line.split()) <= 10
                     and len(LETTER.findall(line)) >= 8 and not line.endswith("."))
    if not CHAPTER.match(line) and not upper_heading:
        return None
    numbered = re.match(r"(\d+(?:\.\d+)*)[.)]?\s", line)
    return min(numbered[1].count("."), 5) if numbered else int(bool(re.match(r"^(?:подраздел|section)", line, re.I)))


def inferred(text):
    for match in re.finditer(r"[^\n]+", text):
        line = match[0].strip()
        level = heading_level(line)
        if level is not None:
            yield line, level, match.start()


def utf16(text):
    return len(text.encode("utf-16-le", errors="replace")) // 2


class Edition:
    def __init__(self):
        self.pages = []
        self.toc = []
        self.size = 0

    def add(self, text):
        """Split into stable text pages, preserving paragraph boundaries when possible."""
        self.size += len(text)
        if self.size > 30_000_000:
            raise ValueError("Текст книги слишком велик для читалки.")
        starts = []
        lo = 0
        while lo < len(text):
            hi = min(lo + PAGE_SIZE, len(text))
            if hi < len(text):
                cut = max(text.rfind("\n\n", lo+PAGE_SIZE//2, hi), text.rfind("\n", lo+PAGE_SIZE*3//4, hi))
                if cut < 0:
                    cut = text.rfind(" ", lo+PAGE_SIZE*3//4, hi)
                if cut >= 0:
                    hi = cut + 1
            raw = text[lo:hi]
            body = raw.strip()
            if body:
                self.pages.append(body)
                starts.append((lo+len(raw)-len(raw.lstrip()), len(self.pages)))
            lo = hi
        offsets = [part[0] for part in starts]

        def locate(offset):
            if not starts:
                return None
            start, number = starts[max(0, bisect_right(offsets, offset)-1)]
            return number, utf16(self.pages[number-1][:max(0, offset-start)])
        return locate

    def add_headings(self, locate, heads):
        for title, level, position in heads:
            point = locate(position)
            if point and title.strip():
                self.toc.append(entry(title, level, *point))


def plain_edition(path):
    if path.stat().st_size > 64 << 20:
        raise ValueError("Текстовый файл больше 64 МБ.")
    raw = readers.decode(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")
    heads = []
    markup = readers.suffix(path) in (".md", ".markdown")
    if markup:
        fence = None
        offset = 0
        lines = raw.splitlines(keepends=True)
        for i, original in enumerate(lines):
            row = original.rstrip("\n")
            token = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", row)
            if token:
                if fence is None:
                    fence = token[1]
                elif token[1][0] == fence[0] and len(token[1]) >= len(fence) and not token[2].strip():
                    fence = None
            elif not fence:
                title = re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", row)
                if title:
                    heads.append((title[2], len(title[1])-1, offset))
                    lines[i] = (" " * title.start(2) + title[2].ljust(len(row)-title.start(2))
                                + ("\n" if original.endswith("\n") else ""))
                elif i and re.fullmatch(r" {0,3}(=+|-+)[ \t]*", row):
                    previous = lines[i-1].strip()
                    if previous and len(previous) <= 135:
                        heads.append((previous, int("-" in row), offset-len(lines[i-1])))
                        lines[i] = " " * len(row) + ("\n" if original.endswith("\n") else "")
            offset += len(original)
        if heads:
            raw = "".join(lines)
    else:
        for match in re.finditer(r"(?m)^([^\n]{3,135})\n([=\-])\2{3,}\s*$", raw):
            heads.append((match[1], int(match[2] == "-"), match.start()))
    edition = Edition()
    locate = edition.add(raw)
    edition.add_headings(locate, heads or inferred(raw))
    return edition


class ContentsHTML(readers.HTMLText):
    """Render EPUB text and remember heading/anchor offsets."""
    def __init__(self):
        super().__init__()
        self.text_offset = 0
        self.anchors = {}
        self.heads = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        original = len(self.parts)
        super().handle_starttag(tag, attrs)
        self.text_offset += sum(len(part) for part in self.parts[original:])
        if self.skip:
            return
        attrs = dict(attrs)
        anchor = attrs.get("id") or attrs.get("name")
        if anchor:
            self.anchors.setdefault(anchor, self.text_offset)
        if re.fullmatch("h[1-6]", tag):
            self.current = (int(tag[1])-1, self.text_offset, [])
        elif tag in ("p", "blockquote", "li"):
            self.parts.append("\n")
            self.text_offset += 1

    def handle_endtag(self, tag):
        if self.current and re.fullmatch("h[1-6]", tag):
            level, start, pieces = self.current
            self.heads.append((" ".join("".join(pieces).split()), level, start))
            self.current = None
        original = len(self.parts)
        super().handle_endtag(tag)
        self.text_offset += sum(len(part) for part in self.parts[original:])

    def handle_data(self, text):
        if not self.skip:
            text = re.sub(r"\s+", " ", text)
            self.parts.append(text)
            self.text_offset += len(text)
            if self.current:
                self.current[2].append(text)


def linked_path(base, href):
    name, _, fragment = href.partition("#")
    return (posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(name))) if name else base,
            unquote(fragment))


def epub_toc(archive, opf, manifest):
    nav = next((v for v in manifest.values() if "nav" in v.get("properties", "").split()), None)
    if nav is not None:
        file, _ = linked_path(opf, nav["href"])
        try:
            root = readers.xml(readers.zipread(archive, file))
            nav_node = next(n for n in root.iter() if readers.tag(n) == "nav"
                            and any("toc" in value.split() for key, value in n.attrib.items()
                                    if key.rsplit("}", 1)[-1] in ("type", "role")))
            def walk(node, level=0):
                for child in node:
                    if readers.tag(child) == "li":
                        link = next((a for a in child if readers.tag(a) == "a" and a.get("href")), None)
                        if link is not None:
                            yield "".join(link.itertext()), level, linked_path(file, link.get("href"))
                        yield from walk(child, level+1)
                    else:
                        yield from walk(child, level)
            items = list(walk(nav_node))
            if items:
                return items
        except (KeyError, StopIteration, readers.ET.ParseError, ValueError):
            pass
    ncx = next((v for v in manifest.values() if v.get("media-type") == "application/x-dtbncx+xml"), None)
    if ncx is not None:
        file, _ = linked_path(opf, ncx["href"])
        try:
            root = readers.xml(readers.zipread(archive, file))
            def points(node, level=0):
                for child in node:
                    if readers.tag(child) == "navPoint":
                        label = next((n for n in child if readers.tag(n) == "navLabel"), None)
                        content = next((n for n in child if readers.tag(n) == "content"), None)
                        if label is not None and content is not None and content.get("src"):
                            yield "".join(label.itertext()), level, linked_path(file, content.get("src"))
                        yield from points(child, level+1)
                    elif readers.tag(child) == "navMap":
                        yield from points(child, level)
            return list(points(root))
        except (KeyError, readers.ET.ParseError, ValueError):
            pass
    return []


def epub_edition(path):
    edition = Edition()
    documents = {}
    fallback = []
    with ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > 600 << 20:
            raise ValueError("Архив слишком большой.")
        container = readers.xml(readers.zipread(archive, "META-INF/container.xml"))
        opf = next(node["full-path"] for node in (el.attrib for el in container.iter()
                   if readers.tag(el) == "rootfile") if "full-path" in node)
        package = readers.xml(readers.zipread(archive, opf))
        manifest = {n.get("id"): n.attrib for n in package.iter() if readers.tag(n) == "item"}
        for n in package.iter():
            if readers.tag(n) != "itemref" or n.get("idref") not in manifest:
                continue
            name, _ = linked_path(opf, manifest[n.get("idref")]["href"])
            if not name.lower().endswith((".html", ".htm", ".xhtml")) or name in documents:
                continue
            parser = ContentsHTML()
            parser.feed(readers.decode(readers.zipread(archive, name)))
            parser.close()
            text = "".join(parser.parts)
            locate = edition.add(text)
            documents[name] = (locate, parser.anchors)
            fallback.append((locate, parser.heads or list(inferred(text))))
        for title, level, (filename, anchor) in epub_toc(archive, opf, manifest):
            if filename in documents:
                locate, anchors = documents[filename]
                edition.add_headings(locate, [(title, level, anchors.get(anchor, 0))])
    if not edition.toc:
        for locate, heads in fallback:
            edition.add_headings(locate, heads)
    return edition


def fb2_edition(path):
    edition = Edition()
    if readers.suffix(path) == ".fb2.zip":
        with ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".fb2")]
            if len(names) != 1:
                raise ValueError("В архиве должен быть один FB2.")
            raw = readers.zipread(archive, names[0], 80 << 20)
    else:
        if path.stat().st_size > 80 << 20:
            raise ValueError("Файл FB2 слишком большой.")
        raw = path.read_bytes()
    root = readers.xml(raw)
    parts, heads = [], []
    offset = 0

    def append(text):
        nonlocal offset
        if text.strip():
            parts.append(text.strip()+"\n\n")
            offset += len(parts[-1])

    def walk(section, depth):
        for child in section:
            tag = readers.tag(child)
            if tag == "section":
                walk(child, depth + 1)
            elif tag in ("title", "subtitle"):
                title = " ".join(" ".join(child.itertext()).split())
                heads.append((title, max(0, depth+int(tag=="subtitle")), offset))
                append(title)
            elif tag in ("p", "v", "text-author"):
                append("".join(child.itertext()))
            elif tag in ("epigraph", "cite", "poem", "stanza", "table", "tr", "td", "th", "annotation"):
                walk(child, depth)
    for body in root:
        if readers.tag(body) == "body":
            walk(body, -1)
    text = "".join(parts)
    locate = edition.add(text)
    edition.add_headings(locate, heads or inferred(text))
    return edition


@lru_cache(maxsize=2)
def text_edition(path, signature):
    ext = readers.suffix(path)
    return epub_edition(path) if ext == ".epub" else fb2_edition(path) if ext.startswith(".fb2") else plain_edition(path)


def locked_pdf(func):
    from functools import wraps
    @wraps(func)
    def call(*args, **kwargs):
        with readers.PDF_LOCK:
            return func(*args, **kwargs)
    return call


@lru_cache(maxsize=6)
@locked_pdf
def pdf_info(path, signature):
    import pypdfium2
    pdf = pypdfium2.PdfDocument(str(path))
    try:
        pages = len(pdf)
        toc = []
        for item in pdf.get_toc():
            destination = item.get_dest()
            index = destination.get_index() if destination is not None else None
            title = item.get_title()
            if title and index is not None and 0 <= index < pages:
                toc.append(entry(title, item.level, index+1))
        return pages, toc
    finally:
        pdf.close()


def reflow(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00ad", "")
    paragraphs, current = [], ""
    for row in text.split("\n"):
        line = " ".join(row.split())
        if not line or heading_level(line) is not None or (row.startswith(("  ", "\t")) and current.rstrip().endswith((".", "!", "?"))):
            if current:
                paragraphs.append(current)
                current = ""
            if line and heading_level(line) is not None:
                paragraphs.append(line)
                continue
        if not line:
            continue
        if re.search(r"[^\W\d_]-$", current) and line[0].islower():
            current = current[:-1] + line
        else:
            current += (" " if current else "") + line
    if current:
        paragraphs.append(current)
    return "\n\n".join(paragraphs)


def rendered_page(page, *, for_ocr=False):
    limits = (4, 2900) if for_ocr else (2.5, 1600)
    bitmap = page.render(scale=min(limits[0], limits[1]/max(page.get_size())), grayscale=for_ocr)
    try:
        # Detach the pixels before releasing the PDFium lock and bitmap.
        return bitmap.to_pil().convert("L" if for_ocr else "RGB").copy()
    finally:
        bitmap.close()


@locked_pdf
def pdf_image(path, number):
    import pypdfium2
    pdf = pypdfium2.PdfDocument(str(path))
    try:
        page = pdf[number-1]
        try:
            image = rendered_page(page)
        finally:
            page.close()
    finally:
        pdf.close()
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=88)
    return {"image": "data:image/jpeg;base64,"+base64.b64encode(out.getvalue()).decode("ascii")}


def large_image(page):
    import pypdfium2.raw as pdfium
    width, height = page.get_size()
    area = 0
    try:
        for image in page.get_objects(filter=(pdfium.FPDF_PAGEOBJ_IMAGE,), max_depth=3):
            left, bottom, right, top = image.get_bounds()
            area += max(0,right-left)*max(0,top-bottom)
            if area >= width*height*.35:
                return True
    except (RuntimeError, ValueError):
        pass
    return False


@locked_pdf
def extract_pdf_inputs(path, number, previous, gpu, cpu):
    """Use embedded text and optional GPU recognition under the PDFium lock."""
    import pypdfium2
    pdf = pypdfium2.PdfDocument(str(path))
    try:
        page = pdf[number-1]
        try:
            bounded = alternate = reader_ocr.Text()
            layer = None
            try:
                layer = page.get_textpage()
                bounded = reader_ocr.Text(layer.get_text_bounded())
            except (RuntimeError, ValueError, OSError):
                pass
            try:
                mixed = bounded.metrics()[0] < 220 and large_image(page)
                if bounded.complete() and not mixed:
                    return bounded, None, False, False
                if layer is not None:
                    try:
                        alternate = reader_ocr.Text(layer.get_text_range())
                    except (RuntimeError, ValueError, OSError, AssertionError):
                        pass
            finally:
                if layer is not None:
                    layer.close()
            candidate = reader_ocr.prefer(bounded, alternate, previous)
            if gpu and (not candidate.complete() or mixed and candidate.metrics()[0] < 180):
                try:
                    from scan_gpu import recognize
                    gpu_text = reader_ocr.Text(recognize(path,page,number),"paddle")
                    candidate = reader_ocr.prefer(candidate,gpu_text)
                except Exception:
                    # An unavailable CUDA provider must not prevent CPU recovery.
                    pass
            # A small layer over a scan can be just a heading or a running footer.
            # Run the CPU engine too if such a page hasn't yielded a substantial body.
            raster = None
            if cpu and (not candidate.complete() or mixed and candidate.metrics()[0] < 180):
                try:
                    raster = rendered_page(page, for_ocr=True)
                except (RuntimeError, ValueError, OSError):
                    pass
            incomplete_layer = mixed and candidate.metrics()[0] < 180
            return candidate, raster, mixed or not bounded.complete(), incomplete_layer
        finally:
            page.close()
    finally:
        pdf.close()


def indexed_page_text(con, book, number):
    if book is None:
        return ""
    text = ""
    for row in con.execute("SELECT body FROM chunks WHERE book=? AND page=? ORDER BY id", (book,number)):
        chunk = " ".join(row["body"].split())
        if not chunk:
            continue
        overlap = next((size for size in range(min(len(text),len(chunk),200),24,-1)
                        if text.endswith(chunk[:size])),0)
        if overlap:
            text += chunk[overlap:]
        else:
            text += ("\n\n" if text else "")+chunk
    return text


def pdf_page(path, signature, number, image, *, book=None):
    if image:
        return pdf_image(path,number)
    cpu = reader_ocr.tesseract_config()
    gpu = readers.gpu_ocr_available()
    pipeline = recovery_pipeline(gpu,cpu)
    with engine.database() as con:
        recovered = con.execute(
            "SELECT pipeline,text,method,confidence,partial FROM reader_recovery WHERE signature=? AND page=?",
            (signature,number)).fetchone()
        cached = recovered if recovered and recovered["pipeline"]==pipeline else None
        if not cached:
            legacy = con.execute("SELECT text FROM reader_ocr WHERE signature=? AND page=?",(signature,number)).fetchone()
            indexed = indexed_page_text(con,book,number)
    if cached:
        result = reader_ocr.Text(cached["text"],cached["method"],cached["confidence"])
        partial = bool(cached["partial"])
    else:
        previous = reader_ocr.prefer(
            reader_ocr.Text(recovered["text"],recovered["method"],recovered["confidence"]) if recovered else reader_ocr.Text(),
            reader_ocr.Text(legacy["text"],"legacy") if legacy else reader_ocr.Text(),
            reader_ocr.Text(indexed,"index"),
        )
        result, raster, attempted, incomplete_layer = extract_pdf_inputs(path,number,previous,gpu,cpu)
        if raster is not None:
            result = reader_ocr.recover(raster,cpu,result)
        partial = attempted and (not result.complete() or incomplete_layer and result.metrics()[0] < 180)
        # A failed attempt can be retried by reopening the page, e.g. after installing OCR.
        if (attempted or result.ocr) and result.readable():
            with engine.database() as con:
                con.execute("INSERT OR REPLACE INTO reader_recovery VALUES(?,?,?,?,?,?,?)",
                            (signature,number,pipeline,result.value,result.method,result.confidence,int(partial)))
    text = reflow(result.value) if result.readable() else ""
    headings = [entry(title,depth,number,utf16(text[:offset])) for title,depth,offset in inferred(text)]
    if headings:
        with engine.database() as con:
            con.executemany("INSERT OR REPLACE INTO reader_pdf_heading VALUES(?,?,?,?,?)",
                            [(signature,number,item["title"],item["depth"],item["offset"]) for item in headings])
    return {"text":text,"scan":not bool(text),"ocr":result.ocr and bool(text),"partial":partial,"headings":headings}

def pdf_fallback_toc(book, signature, pages):
    with engine.database() as con:
        chunks = con.execute("SELECT page,body FROM chunks WHERE book=? AND page>0 ORDER BY page,id", (book,))
        cache = con.execute("SELECT page,text FROM reader_ocr WHERE signature=? ORDER BY page", (signature,))
        headings = {(row[0], title): entry(title, depth, row[0])
                    for rows in (chunks, cache) for row in rows if row[0] <= pages
                    for title, depth, _ in inferred(reflow(row[1]))}
        for row in con.execute("SELECT title,depth,page,offset FROM reader_pdf_heading WHERE signature=?",
                               (signature,)):
            if row["page"] <= pages:
                headings[(row["page"], row["title"])] = dict(row)
    return sorted(headings.values(), key=lambda item: item["page"])


def locate_excerpt(pages, excerpt):
    snippet = " ".join(excerpt.split())
    if not snippet:
        return None
    pieces = snippet.split()
    starts = list(dict.fromkeys(" ".join(pieces[i:i+9]) for i in (0, 3, 8) if i+3 <= len(pieces)))
    if not starts:
        starts = [snippet]
    for index, page in enumerate(pages, 1):
        for needle in starts:
            if needle in " ".join(page.split()):
                return index
    return None


def state(book, signature):
    with engine.database() as con:
        coords = con.execute("SELECT page,scroll FROM reader_position WHERE book=? AND signature=?", (book, signature)).fetchone()
        seen = [row[0] for row in con.execute("SELECT page FROM reader_seen WHERE book=? AND signature=?", (book, signature))]
        marks = [dict(row) for row in con.execute(
            "SELECT id,page,start,end,quote,note FROM reader_marks WHERE book=? AND signature=? ORDER BY page,start,id",
            (book, signature))]
        theme = con.execute("SELECT theme FROM reader_settings WHERE id=1").fetchone()
    return {"position": dict(coords) if coords else None, "seen": seen, "marks": marks,
            "theme": theme[0] if theme else "paper"}


def handle(data):
    action = data.get("action")
    if action == "theme":
        theme = string(data.get("theme"), 12)
        if theme not in THEMES:
            raise ValueError("Неизвестная тема читалки.")
        with engine.database() as con:
            con.execute("INSERT OR REPLACE INTO reader_settings VALUES(1,?)", (theme,))
        return {"ok": True}
    book, signature, path = book_path(data)
    kind = readers.suffix(path)
    pdf = kind == ".pdf"
    edition = None if pdf else text_edition(path, signature)
    total, toc = pdf_info(path, signature) if pdf else (len(edition.pages), edition.toc)
    if not total:
        raise ValueError("В файле нет читаемых страниц.")
    if action == "open":
        native = bool(toc) if pdf else True
        if pdf and not toc:
            toc = pdf_fallback_toc(book, signature, total)
        excerpt = string(data.get("excerpt", ""), 350)
        return {**state(book, signature), "total": total, "toc": toc[:4000], "pdf": pdf,
                "native_toc": native, "browser": pdf or kind in (".txt", ".md", ".markdown", ".rst"),
                "target": locate_excerpt(edition.pages, excerpt) if not pdf else None}
    if action == "delete":
        with engine.database() as con:
            con.execute("DELETE FROM reader_marks WHERE id=? AND book=? AND signature=?",
                        (integer(data.get("mark"), 1), book, signature))
        return {"ok": True}
    number = integer(data.get("page"), 1, total)
    if action in ("page", "image", "headings"):
        if pdf:
            result = pdf_page(path,signature,number,action=="image",book=book)
            return {"headings": result["headings"]} if action == "headings" else result
        if action != "page":
            raise ValueError("У файла нет изображения страницы.")
        return {"text": edition.pages[number-1], "scan": False}
    with engine.database() as con:
        if action == "position":
            scroll = integer(data.get("scroll"), 0, 100000)
            con.execute("INSERT OR REPLACE INTO reader_position VALUES(?,?,?,?)", (book, signature, number, scroll))
        elif action == "seen":
            con.execute("INSERT OR IGNORE INTO reader_seen VALUES(?,?,?)", (book, signature, number))
        elif action == "mark":
            start = integer(data.get("start"), 0, 2000000)
            end = integer(data.get("end"), start, 2000000)
            quote = string(data.get("quote", ""), 32000)
            note = string(data.get("note", ""), 12000)
            if data.get("mark") is not None:
                cursor = con.execute("UPDATE reader_marks SET note=? WHERE id=? AND book=? AND signature=? AND page=?",
                                     (note, integer(data["mark"], 1), book, signature, number))
                if not cursor.rowcount:
                    raise ValueError("Закладка не найдена.")
                mark = data["mark"]
            else:
                mark = con.execute("INSERT INTO reader_marks(book,signature,page,start,end,quote,note) VALUES(?,?,?,?,?,?,?)",
                                   (book, signature, number, start, end, quote, note)).lastrowid
            return {"id": mark, "page": number, "start": start, "end": end, "quote": quote, "note": note}
        else:
            raise ValueError("Неизвестная команда читалки.")
    return {"ok": True}
