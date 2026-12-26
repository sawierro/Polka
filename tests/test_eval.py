import unittest
from evals.metrics.ranking import metrics


class Ranking(unittest.TestCase):
    def test_metrics(self):
        result=metrics(['a','b','c'],{'b','d'},3)
        self.assertEqual(result['recall'],.5)
        self.assertEqual(result['mrr'],.5)
        self.assertAlmostEqual(result['ndcg'],.3868528,places=6)

    def test_scope_and_order(self):
        import engine

        self.assertEqual(engine.rerank('красная ягода',[
            dict(body='ягода',id=1),dict(body='красная ягода',id=2)]),[2,1])
