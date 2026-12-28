"""Audit each file, OCR candidate, FTS record and CUDA embedding."""
import csv
import json
import re
import sqlite3
import engine
import pypdfium2 as pdfium

def page_report(path, signature, cache):
    if path.suffix.lower()!=".pdf":
        return {}
    if " EN " in path.name:
        signature += ":en5"
    scans = dict(cache.execute("SELECT page,text FROM pages WHERE signature=?", (signature,)))
    doc = pdfium.PdfDocument(str(path))
    thin = []
    absent = []
    candidates = 0
    letters = re.compile(r"[a-zа-яё]",re.I)
    try:
        for index in range(len(doc)):
            page = doc[index]
            try:
                tp = page.get_textpage()
                try:
                    native = tp.get_text_bounded()
                finally:
                    tp.close()
            finally:
                page.close()
            if len(letters.findall(native))>=35:
                continue
            candidates += 1
            if index+1 not in scans:
                absent.append(index+1)
            elif len(letters.findall(scans[index+1]))<35:
                thin.append(index+1)
        return {"pdf_pages":len(doc), "ocr_needed":candidates, "ocr_checked":candidates-len(absent),
                "ocr_missing":absent, "sparse":thin}
    finally:
        doc.close()

def audit():
    sources = {p.relative_to(engine.BOOKS).as_posix():p for p in engine.files()}
    with engine.database() as db:
        rows = [dict(row) for row in db.execute("""SELECT b.path,b.signature,b.n,b.error,b.ocr,b.thin,
            count(c.id) AS fragments,count(v.id) AS vectors,count(w.rowid) AS searchable
            FROM books b LEFT JOIN chunks c ON c.book=b.id
            LEFT JOIN vec v ON v.id=c.id AND v.model=? AND length(v.vec)=?
            LEFT JOIN words w ON w.rowid=c.id GROUP BY b.id ORDER BY b.path""",(engine.embedding_version(),engine.encoder.BYTES))]
        assert {r["path"] for r in rows} == set(sources)
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("pragma quick_check").fetchone()[0]=="ok"
        assert db.execute("SELECT count(*) FROM words").fetchone()[0]==sum(r["fragments"] for r in rows)
    cache=sqlite3.connect(engine.STATE/"pages.sqlite3",timeout=30)
    try:
        for r in rows:
            path=sources[r["path"]]
            r["unchanged"]=engine.digest(path)==r["signature"]
            r.update(page_report(path,r["signature"],cache))
            r["ok"]=bool(r["unchanged"] and not r["error"] and
                r["searchable"]==r["fragments"]==r["vectors"]==r["n"]>0 and not r.get("ocr_missing"))
    finally:
        cache.close()
    with (engine.STATE/"coverage.csv").open("w",encoding="utf-8-sig",newline="") as out:
        report=csv.writer(out,delimiter=";")
        report.writerow(["Книга","Страниц PDF","Направлено на OCR","Проверено OCR","Добавлено из OCR",
                         "Страницы с малым количеством текста","Страницы без проверки","Фрагментов","В полнотекстовом поиске","Векторов","Статус"])
        for r in rows:
            report.writerow([r["path"],r.get("pdf_pages",""),r.get("ocr_needed",0),r.get("ocr_checked",0),r["ocr"],
                             ",".join(map(str,r.get("sparse",[]))),",".join(map(str,r.get("ocr_missing",[]))),
                             r["fragments"],r["searchable"],r["vectors"],"OK" if r["ok"] else r["error"] or "Проверить"])
    (engine.STATE/"coverage.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    print("files",len(rows),"ready",sum(r["ok"] for r in rows),flush=True)
    for k in ("pdf_pages","ocr_needed","ocr_checked","ocr","fragments","vectors","searchable"):
        print(k,sum(r.get(k,0) for r in rows),flush=True)
    print("sparse",sum(len(r.get("sparse",[])) for r in rows),flush=True)
    problems=[r["path"] for r in rows if not r["ok"]]
    if problems:
        raise ValueError(problems[:12])

if __name__=="__main__":
    audit()
