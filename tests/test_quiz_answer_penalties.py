"""Cumulative answer penalties apply to the actual five-question allocation."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from equipment_lookup import normalize
from ship_quiz import KST, QuizService, RANKED_COOLDOWN_ROOM_ID

ROOM = RANKED_COOLDOWN_ROOM_ID


class AnswerPenaltyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'quiz.sqlite3'
        self.now = datetime(2026, 12, 3, 16, tzinfo=KST)
        self.catalog = Mock(answers={normalize('정답함'): {1}}, details={})
        self.catalog.choose.return_value = dict(sid=1, family=1, name='정답함',
            kind='구축', nation='일본', stage='미개장', stats={}, equipment=[], helpers=[])
        self.service = QuizService(self.catalog, self.path, lambda: self.now)
        self.service.handle('!퀴즈순위', ROOM, 'winner', '정답자')

    def seed_rank(self, rank, room=ROOM):
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM scores WHERE room=?', (room,))
            db.executemany('INSERT INTO scores VALUES (?,?,?,?)',
                [(room, 'winner' if n == rank else f'p{n}', f'이름{n}', 20000-n*100)
                 for n in range(1, 13)])

    def send(self, command, player='winner', room=ROOM):
        return self.service.handle(command, room, player, player)

    def start(self, number, room=ROOM):
        self.assertIn('[칸무스 퀴즈', self.send('!퀴즈', f'issuer{number}', room))

    def wait_first(self, rank):
        if rank <= 5:
            self.assertIn('최초 정답 제출', self.send('!정답 정답함'))
            self.now += timedelta(seconds=29)
            self.assertIn('1초 후', self.send('!정답 정답함'))
            self.now += timedelta(seconds=1)

    def test_agreed_table_initial_wait_and_retry_boundaries(self):
        for rank, base, step in [(1,30,30),(2,30,30),(3,30,30),(4,15,30),
                                 (5,15,30),(6,15,15),(10,15,15),(11,15,0)]:
            with self.subTest(rank=rank):
                with sqlite3.connect(self.path) as db:
                    db.execute('DELETE FROM rooms')
                self.seed_rank(rank)
                for won in range(5):
                    self.start(won+1)
                    self.wait_first(rank)
                    self.assertIn('틀렸습니다', self.send('!정답 오답'))
                    seconds = base + won*step
                    self.assertIn(f'{seconds}초마다', self.send('!정답 정답함'))
                    self.now += timedelta(seconds=seconds-1)
                    self.assertIn('1초 후', self.send('!정답 정답함'))
                    self.now += timedelta(seconds=1)
                    self.assertIn('정답!', self.send('!정답 정답함'))

    def test_correct_answer_resets_retry_timer_but_keeps_bonus_in_same_batch(self):
        self.seed_rank(1)
        self.start(1)
        self.wait_first(1)
        self.send('!정답 정답함')
        self.start(2)
        self.wait_first(1)
        # Despite the previous win, first submission waits only the fixed 30 seconds.
        self.assertIn('정답!', self.send('!정답 정답함'))
        self.start(3)
        self.wait_first(1)
        self.send('!정답 오답')
        self.assertIn('90초마다', self.send('!정답 정답함'))

    def test_restart_and_clock_refill_preserve_bonus_until_sixth_question(self):
        self.seed_rank(1)
        self.start(1)
        self.wait_first(1)
        self.send('!정답 정답함')
        self.now = self.now.replace(hour=18)
        for number in range(2, 6):
            self.start(number)
            self.service = QuizService(self.catalog, self.path, lambda: self.now)
            self.wait_first(1)
            self.assertIn('정답!', self.send('!정답 정답함'))
        self.start(6)
        self.wait_first(1)
        self.send('!정답 오답')
        self.assertIn('30초마다', self.send('!정답 정답함'))
        self.now += timedelta(seconds=30)
        self.send('!정답 정답함')
        with sqlite3.connect(self.path) as db:
            state = json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0])
        self.assertEqual(state['answer_penalties']['players']['winner'], 30)
        self.assertTrue(state['answer_penalties']['period'].endswith('questions:6'))

    def test_sixth_rank_other_player_and_other_room_can_answer_immediately(self):
        self.seed_rank(6)
        for number in (1, 2):
            self.start(number)
            self.assertIn('정답!', self.send('!정답 정답함'))
        self.start(3)
        self.assertIn('정답!', self.send('!정답 정답함', player='p12'))
        self.seed_rank(1, room='other')
        for number in range(1, 4):
            self.start(number, room='other')
            self.assertIn('정답!', self.send('!정답 정답함', room='other'))

    def test_rank_change_preserves_each_awarded_increment(self):
        self.seed_rank(6)
        self.start(1)
        self.send('!정답 정답함')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE scores SET points=19550 WHERE room=? AND player=?', (ROOM, 'winner'))
        self.start(2)
        self.wait_first(5)
        self.assertIn('정답!', self.send('!정답 정답함'))
        self.start(3)
        self.wait_first(5)
        self.send('!정답 오답')
        self.assertIn('60초마다', self.send('!정답 정답함'))

    def test_old_bonus_is_halved_once_without_changing_scores_or_usage(self):
        self.seed_rank(1)
        self.start(1)
        self.wait_first(1)
        self.send('!정답 정답함')
        self.start(2)
        with sqlite3.connect(self.path) as db:
            state = json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0])
            state['answer_penalties'].pop('version')
            state['answer_penalties']['players']['winner'] = 120
            db.execute('UPDATE rooms SET state=? WHERE room=?',(json.dumps(state), ROOM))
        for _ in range(2):
            self.send('!퀴즈순위')
        self.wait_first(1)
        self.send('!정답 오답')
        self.assertIn('90초마다', self.send('!정답 정답함'))
        with sqlite3.connect(self.path) as db:
            state = json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0])
        self.assertEqual(state['count'], 2)
        self.assertEqual(state['answer_penalties']['players']['winner'], 60)

    def test_new_base_period_resets_bonus_but_not_fixed_initial_wait(self):
        self.seed_rank(1)
        self.start(1)
        self.wait_first(1)
        self.send('!정답 정답함')
        self.now = self.now.replace(hour=3) + timedelta(days=1)
        self.start(1)
        self.wait_first(1)
        self.send('!정답 오답')
        self.assertIn('30초마다', self.send('!정답 정답함'))
