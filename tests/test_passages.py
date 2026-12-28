import math
import unittest
from unittest.mock import patch

from evals.metrics.passages import paired_delta, score
from evals.runners import passages


def span(start, end, revision='a'):
    return dict(revision_id=revision, start=start, end=end)


class PassageMetrics(unittest.TestCase):
    def setUp(self):
        self.case = dict(query_id='x', allowed_revision_ids=['a', 'b'],
                         evidence_groups=[[span(5, 10), span(30, 40)], [span(1, 3, 'b')]],
                         partial_spans=[span(12, 14)], forbidden_spans=[span(50, 60)])

    def test_partial_alternatives_and_duplicates(self):
        rows = [span(5, 9), span(11, 20), span(3, 10), span(30, 40), span(0, 3, 'b')]
        result = score(self.case, rows)
        self.assertEqual(result['grades'], [0, 1, 2, 0, 2])
        self.assertEqual(result['mrr'], 1/3)
        self.assertEqual(result['complete_rank'], 5)
        self.assertEqual(result['recall50'], 1)
        ideal = 3 + 3/math.log2(3) + 1/2
        self.assertAlmostEqual(result['ndcg10'], (1/math.log2(3) + 3/2 + 3/math.log2(6))/ideal)

    def test_recall_cutoff(self):
        result = score(self.case, [span(5, 10)] * 50 + [span(1, 3, 'b')])
        self.assertEqual(result['recall50'], .5)
        self.assertFalse(result['all50'])

    def test_failure_even_outside_metric_cutoff(self):
        for hit in (span(49, 51), span(1, 3, 'c')):
            with self.assertRaises(ValueError):
                score(self.case, [span(5, 10)] * 50 + [hit])
        score(self.case, [span(40, 50)])

    def test_negative_does_not_count_as_recall(self):
        self.case['evidence_groups'] = []
        self.assertEqual(score(self.case, []), {'returned_any': False})
        self.assertEqual(score(self.case, [span(0, 1)]), {'returned_any': True})

    def test_bootstrap(self):
        base = [dict(query_id=k, cluster=k, split='dev', ndcg10=.25) for k in ('a', 'b')]
        new = [dict(row, ndcg10=.5) for row in reversed(base)]
        result = paired_delta(base, new, samples=100)
        self.assertEqual((result['delta'], result['low'], result['high']), (.25, .25, .25))
        with self.assertRaises(ValueError):
            paired_delta(base, new[:1])

    def test_unambiguous_alignment(self):
        book = dict(text='A🪶 Б В', revision_id='a')
        self.assertEqual(passages.locate(book, 'Б'), span(3, 4))
        for text in ('A A', 'BCD'):
            with self.assertRaises(ValueError):
                passages.locate(dict(text=text, revision_id='a'), 'A')


class Benchmark(unittest.TestCase):
    def test_frozen_labels(self):
        revisions, cases, _ = passages.dataset()
        self.assertEqual(len(revisions), 24)
        self.assertEqual(len(cases), 144)
        self.assertEqual(sum(c['answerable'] for c in cases), 132)
        self.assertEqual(sum(len(c['evidence_groups']) for c in cases), 144)
        self.assertEqual(sum(c['split'] == 'dev' for c in cases), 96)
        self.assertEqual(sum(c['category'] == 'ocr' for c in cases), 5)
        first = cases[0]
        with self.assertRaises(ValueError):
            passages.validate(list(revisions.values()), [dict(first, split='holdout')])
        with self.assertRaises(ValueError):
            passages.validate(list(revisions.values()), [dict(first, allowed_revision_ids=[])])

    def test_retrieval_on_isolated_index(self):
        import engine
        db = engine.DB
        report = passages.run('dev', ('lexical', 'lexical-rerank'))
        self.assertEqual(engine.DB, db)
        self.assertEqual(report['chunks'], 140)
        for key, mode in report['modes'].items():
            self.assertEqual(len(mode['cases']), 96)
            self.assertEqual(mode['summary']['negative'], 8)
            for row in mode['cases']:
                self.assertEqual('rerank' in row['stages'], key.endswith('-rerank'))

    def test_semantic_failure_stops_run(self):
        import engine
        with patch.object(engine, 'embed', side_effect=ValueError('no vectors')):
            with self.assertRaisesRegex(ValueError, 'no vectors'):
                passages.run('dev', ('hybrid',))

    def test_query_prompt_and_digest(self):
        from evals.runners import dense
        with patch.object(dense.engine, 'ollama') as call:
            call.return_value = dict(model=dense.QWEN, embeddings=[[1.0] * 4096])
            dense.embed(['площадь'], True, query=True)
            sent = call.call_args.args[1]
            self.assertFalse(sent['truncate'])
            self.assertEqual(sent['input'], [dense.INSTRUCTION + 'площадь'])
            dense.embed(['площадь'], True)
            self.assertEqual(call.call_args.args[1]['input'], ['площадь'])
            call.return_value = dict(model=dense.QWEN, embeddings=[[0.0] * 4096])
            with self.assertRaises(ValueError):
                dense.embed(['площадь'], True)
            call.return_value = {'models': [dict(name=dense.QWEN, digest='a', remote_host='x')]}
            with self.assertRaises(ValueError):
                dense.local_digest()
