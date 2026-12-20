from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

import quiz_finale as finale
from ship_quiz import QuizService, normalize


class FinaleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'quiz.sqlite3'
        self.now = finale.START
        question = dict(sid=1, family=1, name='정답함', nation='일본', kind='구축',
                        stage='미개장', equipment=[], stats={'화력':1,'내구':10})
        self.catalog = Mock(answers={normalize('정답함'):{1}}, details={})
        self.catalog.choose.return_value = question
        self.service = QuizService(self.catalog, self.path, lambda:self.now)
        with sqlite3.connect(self.path) as db:
            db.executemany('INSERT INTO scores VALUES (?,?,?,?)',
                           [(finale.ROOM,str(i),f'사용자{i}',p) for i,p in
                            enumerate((295,238,198,183,123,61,59),1)])

    def send(self, text, player='6', room=finale.ROOM):
        return self.service.handle(text,room,player,'이름변경')

    def test_announces_without_command_and_survives_restart(self):
        send=Mock()
        self.now=finale.START-timedelta(seconds=1)
        finale.tick(self.service,send)
        send.assert_not_called()
        self.now=finale.START
        finale.tick(self.service,send)
        self.service=QuizService(self.catalog,self.path,lambda:self.now)
        finale.tick(self.service,send)
        send.assert_called_once_with(finale.ROOM,finale.NOTICE)
        self.assertNotIn('순위',finale.NOTICE.split('22시')[0])
        self.assertNotIn('상한',finale.NOTICE)

    def test_two_kst_reminders_once_each_even_after_restart(self):
        from datetime import timezone
        send=Mock()
        finale.tick(self.service,send)
        for scheduled,_ in finale.REMINDERS:
            self.now=(scheduled-timedelta(seconds=1)).astimezone(timezone.utc)
            finale.tick(self.service,send)
            previous=send.call_count
            self.now=scheduled.astimezone(timezone.utc)
            finale.tick(self.service,send)
            self.assertEqual(send.call_count,previous+1)
            self.assertEqual(send.call_args.args,(finale.ROOM,finale.REMINDER))
            self.service=QuizService(self.catalog,self.path,lambda:self.now)
            finale.tick(self.service,send)
            self.assertEqual(send.call_count,previous+1)
        self.assertEqual(send.call_count,3)

    def test_late_start_sends_latest_reminder_without_backlog(self):
        self.now=finale.START.replace(hour=21,minute=10)
        send=Mock()
        finale.tick(self.service,send)
        finale.tick(self.service,send)
        send.assert_called_once_with(finale.ROOM,finale.REMINDER)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT kind FROM quiz_finale_notices').fetchall(),
                             [('reminder21',)])

    def test_fever_removes_quota_and_cooldowns_and_counts_all_wins(self):
        self.assertIn('피버타임',self.send('!퀴즈'))
        for n in range(8):
            self.assertIn('정답!',self.send('!정답 정답함'))
            if n < 7:
                self.assertIn('피버타임',self.send('!퀴즈'))
        with sqlite3.connect(self.path) as db:
            st=json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(finale.ROOM,)).fetchone()[0])
            self.assertEqual(st['count'],0)
            self.assertNotIn('personal_starts',st)
            self.assertEqual(st['answer_penalties']['wins']['6'],8)
        self.assertIn('적용 쿨타임 : 0초',self.send('!내점수'))

    def test_dynamic_ceiling_and_frozen_leader(self):
        self.send('!퀴즈')
        self.assertIsNone(self.send('!정답 정답함',player='1'))
        # Bring third to second's current score minus two.
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE scores SET points=236 WHERE room=? AND player=?',(finale.ROOM,'3'))
        reply=self.send('!정답 정답함',player='3')
        self.assertIn('누적 237점',reply)
        self.assertIn('현재 획득 가능한 점수',reply)
        self.send('!퀴즈')
        self.assertIsNone(self.send('!정답 정답함',player='3'))
        self.assertIn('누적 239점',self.send('!정답 정답함',player='2'))
        self.send('!퀴즈')
        self.assertIn('누적 238점',self.send('!정답 정답함',player='3'))
        # Sixth/seventh may freely switch, below fixed fifth's current score.
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE scores SET points=121 WHERE room=? AND player=?',(finale.ROOM,'7'))
        self.send('!퀴즈')
        self.assertIn('누적 122점',self.send('!정답 정답함',player='7'))
        self.send('!퀴즈')
        self.assertIsNone(self.send('!정답 정답함',player='7'))

    def test_end_waits_for_active_then_announces_once_and_never_reopens(self):
        self.send('!퀴즈')
        self.now=finale.END
        send=Mock()
        finale.tick(self.service,send)
        send.assert_not_called()
        self.assertIn('정답!',self.send('!정답 정답함'))
        finale.tick(self.service,send)
        finale.tick(self.service,send)
        self.assertEqual(send.call_count,1)
        self.assertIn('시즌1 최종순위',send.call_args.args[1])
        self.assertIn('시즌1 종료',send.call_args.args[1])
        self.assertIn('시즌1 최종순위',self.send('!퀴즈점수'))
        self.assertIn('종료',self.send('!퀴즈'))
        self.now+=timedelta(days=2)
        self.assertIn('종료',self.send('!퀴즈'))
        self.assertIsNone(self.send('!정답 정답함'))

    def test_no_active_question_at_cutoff_announces_immediately(self):
        self.now=finale.END
        send=Mock()
        finale.tick(self.service,send)
        self.assertEqual(send.call_count,1)
        self.assertIn('시즌1 종료',send.call_args.args[1])
        self.assertEqual(self.send('!퀴즈'),'시즌1이 종료되었습니다.')
        self.assertIn('시즌1 최종순위',self.send('!퀴즈점수'))

    def test_other_rooms_remain_unchanged(self):
        self.assertIn('1/5',self.send('!퀴즈',room='other'))
        self.assertIn('정답!',self.send('!정답 정답함',room='other'))

    def test_failed_announcement_is_not_blindly_resent(self):
        send=Mock(side_effect=TimeoutError())
        finale.tick(self.service,send)
        finale.tick(self.service,send)
        self.assertEqual(send.call_count,1)
