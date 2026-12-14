from types import SimpleNamespace
import unittest
from scripts.quiz_answer_distribution import count_answers

class DistributionTests(unittest.TestCase):
    def test_only_bot_confirmations_count_and_unresolved_names_are_explicit(self):
        catalog=SimpleNamespace(details={1:{'name':'유키카제','kind':'구축'}})
        def log(i,uid,name):
            return {'id':i,'user_id':uid,'message':f'🎉 사용자님 정답!\n정답: {name}\n\n+1점 · 누적 1점'}
        rows=[log(1,99,'유키카제'),log(1,99,'유키카제'),log(2,88,'유키카제'),log(3,99,'옛이름')]
        counts,total,unknown,unsupported=count_answers(rows,'99',catalog)
        self.assertEqual(dict(counts),{'구축':1})
        self.assertEqual((total,unknown,unsupported),(2,1,0))
