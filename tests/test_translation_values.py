import unittest
from unittest.mock import patch

import engine
import offline


class TranslationValuesTests(unittest.TestCase):
    def test_detects_scientific_notation_links_and_swapped_condition(self):
        source = r"Given P(A|B), \(H_0: \mu = 0\), SD = 3.01 and p = 4.61e-2, see [2] and https://example.com/a."
        good = source.replace("Given", "При").replace("3.01", "3,01")
        self.assertEqual(offline.check_values(source, good), [])
        for old, new in (("A|B", "B|A"), ("e-2", "e+2"), ("[2]", "[3]"),
                         ("example.com/a", "example.com/b"), ("H_0", "H_1"), ("SD =", "SE =")):
            with self.subTest(old=old):
                checked = offline.checked_translation(source, good.replace(old, new))
                self.assertTrue(checked["original_used"])
                self.assertEqual(checked["text"], source)

    def test_retries_llm_translation_with_changed_probability(self):
        source = "Read P(A|B) at 95%."
        wrong = "Рассмотрите P(B|A) при 95%."
        good = "Рассмотрите P(A|B) при 95%."
        with patch.object(engine, "translate_llm", side_effect=[wrong, good]) as translate:
            self.assertEqual(offline.translate(source, "llm"), good)
        self.assertTrue(translate.call_args.kwargs["strict"])


if __name__ == "__main__":
    unittest.main()

class SegmentTests(unittest.TestCase):
    def test_connections(self):
        for sep in ('=',':'):
            self.assertTrue(offline.check_values(f'A{sep}5, B{sep}10',f'A{sep}10, B{sep}5'))
        self.assertTrue(offline.check_values('Do not increase 5 mg','Увеличьте 5 мг'))
        self.assertTrue(offline.check_values('5 mg','5 кг'))

    def test_batched_protected_translation(self):
        import study,json
        def adapter(messages,**kwargs):
            parts=json.loads(messages[-1]['content'])['segments']
            return json.dumps({'segments':[dict(id=p['id'],text='word') for p in parts]})
        with patch.object(study,'generate',side_effect=adapter) as generate:
            output=study.translate('слово 810001 '+' '.join(f'слово {i}' for i in range(30)),'English','')
            self.assertIn('810001',output)
            self.assertLessEqual(generate.call_count,3)
