from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from ship_quiz import QuizService, KST, normalize
from iris_identity import configured_bot_id

class BonusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'quiz.sqlite3'
        self.now = datetime(2026,12,11,10,tzinfo=KST)
        q = dict(sid=1,family=1,name='정답함',nation='일본',kind='구축',stage='미개장',equipment=[])
        self.catalog = Mock(answers={normalize('정답함'):{1}}, details={})
        self.catalog.choose.return_value = q
        self.s = QuizService(self.catalog,self.path,lambda:self.now)

    def state(self):
        with sqlite3.connect(self.path) as db:
            return json.loads(db.execute('SELECT state FROM rooms WHERE room=?',('room',)).fetchone()[0])

    def test_unauthorized_is_silent_and_does_not_create_room(self):
        for uid in (None,'','0','222'):
            self.assertIsNone(self.s.handle('!보너스퀴즈','room','111','깡갤봇',bot_id=uid))
        self.catalog.choose.assert_not_called()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM rooms').fetchone()[0],0)

    def test_exhausted_quota_bonus_preserves_counters_and_scores_normally(self):
        self.s.handle('!내점수','room','123','사용자')
        st=self.state();st['count']=5
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE rooms SET state=? WHERE room=?',(json.dumps(st),'room'))
        reply=self.s.handle('!보너스퀴즈','room','111','봇',bot_id='111')
        self.assertTrue(reply.startswith('[칸무스 보너스 퀴즈]'))
        self.assertNotIn('5/5',reply)
        self.assertEqual(self.state()['count'],5)
        self.assertNotIn('personal_starts',self.state())
        self.assertEqual(self.s.handle('!퀴즈','room','123','사용자'),reply)
        self.s = QuizService(self.catalog,self.path,lambda:self.now)
        self.assertEqual(self.s.handle('!보너스퀴즈','room','111','봇',bot_id='111'),reply)
        self.assertEqual(self.catalog.choose.call_count,1)
        result=self.s.handle('!정답 정답함','room','123','사용자')
        self.assertIn('+1점 · 누적 1점',result)
        self.assertFalse(getattr(result, 'followups', ()))
        self.assertNotIn('퀴즈 순위', result)
        self.assertNotIn('다음 문제:', result)
        self.assertEqual(self.state()['daily_answers']['wins']['123'],1)
        self.assertEqual(self.state()['count'],5)

    def test_config_lookup_fail_closed_and_payload_supported(self):
        response=Mock();response.json.return_value={'payload':{'bot_id':111}}
        with patch('iris_identity.requests.get',return_value=response):
            self.assertEqual(configured_bot_id('http://localhost:3000/reply'),'111')
        response.json.return_value={'error':'unavailable','bot_id':111}
        with patch('iris_identity.requests.get',return_value=response):
            self.assertIsNone(configured_bot_id('http://localhost:3000/reply'))
