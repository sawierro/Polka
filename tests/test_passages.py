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
            call.return_value = dict(model=dense.Q4, embeddings=[[1.0] * 4096])
            dense.embed(['площадь'], True, query=True)
            sent = call.call_args.args[1]
            self.assertFalse(sent['truncate'])
            self.assertEqual(sent['input'], [dense.INSTRUCTION + 'площадь'])
            dense.embed(['площадь'], True)
            self.assertEqual(call.call_args.args[1]['input'], ['площадь'])
            call.return_value = dict(model=dense.Q4, embeddings=[[0.0] * 4096])
            with self.assertRaises(ValueError):
                dense.embed(['площадь'], True)
            call.return_value = {'models': [dict(name=dense.Q4, digest='a', remote_host='x')]}
            with self.assertRaises(ValueError):
                dense.local_digest()

class DenseComparison(unittest.TestCase):
    def test_isolation_ends_before_model_calls(self):
        import engine
        revisions, _, _ = passages.dataset()
        with patch.object(engine, 'ollama', return_value='online') as server:
            with passages.snapshot(revisions, False):
                server.assert_not_called()
                self.assertEqual(engine.ollama('tags'), 'online')

    def test_recompute_from_hits_and_reject_bad_inputs(self):
        from evals.runners.compare_dense import observations
        case = dict(query_id='q', split='dev', cluster='c', language_pair='ru-ru',
                    allowed_revision_ids=['a'], forbidden_spans=[], partial_spans=[],
                    evidence_groups=[[span(1, 3)]])
        row = dict(query_id='q', hits=[span(0, 4)], ms=1, ndcg10=0)
        cases = {'q': case}
        spans = [span(0, 4), span(0, 4, 'b')]
        result = observations(dict(cases=[row]), cases, spans)
        self.assertEqual(result[0]['ndcg10'], 1)
        for rows in ([], [row, row], [dict(row, hits=[span(0, 5)])],
                     [dict(row, hits=[spans[1]])]):
            with self.assertRaises(ValueError):
                observations(dict(cases=rows), cases, spans)

class EmbeddingProfiles(unittest.TestCase):
    def test_q8_benchmark_isolated_from_application(self):
        import semantic
        from evals.runners import dense
        tags = [dict(name=dense.QWEN, digest='f'*64,
                     details=dict(family='qwen3', quantization_level='Q8_0'))]
        with patch.object(dense.engine, 'local_models', return_value=tags):
            self.assertIsNone(dense.engine.embedding_version())
            self.assertTrue(dense.local_digest(dense.QWEN).startswith(dense.QWEN + ':'))
            tags[0]['details']['quantization_level'] = 'Q4_K_M'
            with self.assertRaises(ValueError):
                dense.local_digest(dense.QWEN)
        with patch.object(dense.engine, 'ollama') as send:
            send.return_value = dict(model=dense.QWEN, embeddings=[[1.0] * semantic.DIMENSION])
            dense.embed(['query'], dense.QWEN, query=True)
            self.assertEqual(send.call_args.args[1]['model'], dense.QWEN)
            self.assertEqual(send.call_args.args[1]['input'], [semantic.INSTRUCTION + 'query'])
