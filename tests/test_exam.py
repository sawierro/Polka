import unittest
import exam


class Exam(unittest.TestCase):
    def setUp(self):
        self.quiz=dict(question='Когда?',reference='Зимой',criteria=['Период','Условие'],quote='Зимой')
        self.answer=dict(verdict='partial',score=.5,correct_points=['c1'],missing_points=['c2'],
                         errors=[],evidence=['quote_1'],feedback='Уточните условие.')

    def test_quiz_requires_support(self):
        exam.validate_quiz(self.quiz,'Зимой холодно.')
        for bad in (dict(quote='другое'),dict(question='Когда? Ответ зимой'),dict(criteria=[])):
            with self.assertRaises(ValueError):
                exam.validate_quiz(dict(self.quiz,**bad),'Зимой холодно.')

    def test_consistent_score(self):
        exam.validate_grade(self.answer,self.quiz)
        for bad in (dict(score=1.5),dict(score=True),dict(verdict='correct'),dict(missing_points=[]),
                    dict(evidence=['quote_2']),dict(correct_points=['c2']),dict(extra=1)):
            with self.assertRaises(ValueError):
                exam.validate_grade(dict(self.answer,**bad),self.quiz)
