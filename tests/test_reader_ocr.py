import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import reader_ocr


TSV_HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def tsv(words, confidence):
    return TSV_HEADER+"\n".join(f"5\t1\t1\t1\t1\t{i}\t0\t0\t10\t10\t{confidence}\t{word}"
                                 for i,word in enumerate(words.split(),1))


class ReaderOCRTests(unittest.TestCase):
    def test_quality_keeps_partial_text_but_rejects_footer_and_garbage(self):
        for value in (" 12 ", "Стр. 27", "Page 3", "\ufffd"*40, "x x x x x x x x x"):
            self.assertFalse(reader_ocr.Text(value).readable(), value)
        partial = reader_ocr.Text("Глава первая", "tesseract", 75)
        self.assertTrue(partial.readable())
        self.assertFalse(partial.complete())
        self.assertIs(reader_ocr.prefer(partial,reader_ocr.Text("Стр. 3")),partial)

    def test_uses_orientation_after_weak_recognition(self):
        image = Image.new("L",(140,200),255)
        ImageDraw.Draw(image).rectangle((30,30,110,45),fill=0)
        faint = tsv("xxxx garbage fragments", 18)
        good = tsv("This paragraph provides enough words for a readable restored page.", 94)
        with patch.object(reader_ocr,"run_tesseract",side_effect=[faint,faint,faint,"Rotate: 90\n",good]) as run:
            result = reader_ocr.recover(image,("tesseract","eng",True))
        self.assertIn("restored page",result.value)
        self.assertTrue(result.complete())
        self.assertEqual(run.call_args.args[1].size,(200,140))

    def test_blank_image_needs_no_recognition(self):
        with patch.object(reader_ocr,"run_tesseract") as run:
            result=reader_ocr.recover(Image.new("L",(200,300),245),("tesseract","eng",True))
        self.assertFalse(result.readable())
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
