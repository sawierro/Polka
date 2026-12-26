from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import engine
import reader


class TextEditionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_epub_uses_native_nested_toc_and_anchor_offsets(self):
        source = self.root / "Book.epub"
        with ZipFile(source, "w") as archive:
            archive.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
            archive.writestr("OPS/book.opf", '<package><manifest><item id="nav" href="nav.xhtml" properties="nav"/>'
                             '<item id="c" href="chapter.xhtml"/></manifest><spine><itemref idref="c"/></spine></package>')
            archive.writestr("OPS/nav.xhtml", '<html xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc">'
                             '<ol><li><a href="chapter.xhtml#main">Родитель</a><ol>'
                             '<li><a href="chapter.xhtml#sub">Подраздел</a></li></ol></li></ol></nav></body></html>')
            archive.writestr("OPS/chapter.xhtml", '<html><body><h1 id="main">Глава</h1>'
                             '<p>'+('A long example. '*260)+'</p><h2 id="sub">Детали</h2>'
                             '<p>Здесь текст подраздела.</p><script>hidden</script></body></html>')
        book = reader.epub_edition(source)
        first, sub = book.toc
        self.assertEqual((first["depth"], sub["depth"]), (0, 1))
        self.assertGreater(sub["page"], first["page"])
        self.assertIn("Детали", book.pages[sub["page"]-1][sub["offset"]:])
        self.assertNotIn("hidden", "".join(book.pages))

    def test_fb2_sections_do_not_duplicate_text(self):
        source = self.root / "Book.fb2"
        source.write_text('<FictionBook><body><section><title><p>Глава</p></title><p>Главный текст.</p>'
                          '<section><title><p>Подглава</p></title><p>Вот подробности.</p></section>'
                          '<p>Последняя строка.</p></section></body></FictionBook>', encoding="utf-8")
        book = reader.fb2_edition(source)
        self.assertEqual([(n["title"],n["depth"]) for n in book.toc], [("Глава",0),("Подглава",1)])
        self.assertEqual("".join(book.pages).count("Вот подробности."), 1)
        self.assertLess("".join(book.pages).index("Вот подробности."), "".join(book.pages).index("Последняя строка."))

    def test_markdown_preserves_code_and_infers_plain_headings(self):
        path = self.root / "Book.md"
        path.write_text("# Глава\n\n```\n# Код\n```\n\nПодраздел\n-----\n\nТекст.", encoding="utf-8")
        book = reader.plain_edition(path)
        self.assertEqual([(n["title"],n["depth"]) for n in book.toc], [("Глава",0),("Подраздел",1)])
        self.assertIn("# Код", book.pages[0])
        txt = self.root / "Book.txt"
        txt.write_text("Глава 1. Внимание\n\nТекст.\n\n1.2 Примеры\n\nТекст.", encoding="utf-8")
        self.assertEqual([n["depth"] for n in reader.plain_edition(txt).toc], [0,1])

    def test_pdf_reflow_joins_word_breaks_and_detects_sections(self):
        text = reader.reflow("Глава 1. Внимание\r\n\r\nВоспри-\r\nнимать текст.\r\n\r\n1.2 Примеры\r\nДругой текст.")
        self.assertIn("Воспринимать текст.", text)
        self.assertEqual([level for _, level, _ in reader.inferred(text)], [0,1])


class ReaderStateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        state, books = root / "data", root / "books"
        patcher = patch.multiple(engine, STATE=state, BOOKS=books, DB=state/"index.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)
        engine.init()
        self.path = books/"Test.txt"
        self.path.write_text("Глава 1. Контекст\n\nЦитата для закладки. "*110, encoding="utf-8")
        with engine.database() as con:
            self.data = {"signature": engine.digest(self.path, cancellable=False)}
            self.data["id"] = con.execute("INSERT INTO books(path,signature,n) VALUES(?,?,1)",
                                          (self.path.name,self.data["signature"])).lastrowid

    def request(self, action, **data):
        return reader.handle({**self.data,"action":action,**data})

    def test_state_saved_for_each_book_and_version(self):
        self.assertGreater(self.request("open")["total"], 1)
        body=self.request("page",page=2)["text"]
        start=body.index("Цитата")
        mark=self.request("mark", page=2,start=start,end=start+6,quote="Цитата",note="Мысль")
        self.request("mark",page=2,start=start,end=start+6,quote="Цитата",note="Правка",mark=mark["id"])
        self.request("position",page=2,scroll=36000)
        self.request("seen",page=2)
        self.request("seen",page=2)
        reader.handle({"action":"theme","theme":"dark"})
        book=self.request("open")
        self.assertEqual(book["position"],{"page":2,"scroll":36000})
        self.assertEqual(book["seen"],[2])
        self.assertEqual(book["marks"][0]["note"],"Правка")
        self.assertEqual(book["theme"],"dark")
        self.request("delete",mark=mark["id"])
        self.assertEqual(self.request("open")["marks"],[])
        self.path.write_text("Изменённый файл", encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"изменился"):
            self.request("open")

    def test_pdf_recovery_keeps_partial_text_on_screen_and_caches_it(self):
        useful=reader.reader_ocr.Text("Короткий заголовок", "tesseract", 72)
        with patch.object(reader.reader_ocr,"tesseract_config",return_value=None), \
                patch.object(reader.readers,"gpu_ocr_available",return_value=False), \
                patch.object(reader,"extract_pdf_inputs",return_value=(useful,None,True,False)) as extract:
            first=reader.pdf_page(self.path,self.data["signature"],1,False)
            second=reader.pdf_page(self.path,self.data["signature"],1,False)
        self.assertFalse(first["scan"])
        self.assertTrue(first["partial"])
        self.assertEqual(first["text"],"Короткий заголовок")
        self.assertEqual(second,first)
        extract.assert_called_once()

    def test_indexed_page_removes_duplicate_chunk_overlap(self):
        shared="Этот отрывок повторяется в начале следующего блока."
        with engine.database() as con:
            con.executemany("INSERT INTO chunks(book,loc,page,body) VALUES(?,?,?,?)",[
                (self.data["id"],"Стр. 1",1,"Начало. "+shared),
                (self.data["id"],"Стр. 1",1,shared+" Конец."),
            ])
            text=reader.indexed_page_text(con,self.data["id"],1)
        self.assertEqual(text,"Начало. "+shared+" Конец.")

    def test_reindex_preserves_unsearchable_book_id(self):
        self.path.write_text("*****", encoding="utf-8")
        engine.index()
        first=engine.inventory()["books"][0]
        self.assertEqual(first["n"],0)
        engine.index()
        self.assertEqual(engine.inventory()["books"][0]["id"],first["id"])


if __name__ == "__main__":
    unittest.main()
