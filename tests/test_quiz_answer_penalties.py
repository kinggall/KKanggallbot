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

    def test_agreed_table_for_four_wins_and_exact_boundary(self):
        for rank, base, step in [(1,60,60),(2,40,60),(3,30,60),(4,15,60),
                                 (5,15,60),(6,15,30),(10,15,30),(11,15,0)]:
            with self.subTest(rank=rank):
                with sqlite3.connect(self.path) as db:
                    db.execute('DELETE FROM rooms')
                self.seed_rank(rank)
                for won in range(5):
                    self.start(won+1)
                    if won and step:
                        seconds = base + won*step
                        reply = self.send('!정답 정답함')
                        self.assertIn(f'{seconds}초마다', reply)
                        self.now += timedelta(seconds=seconds-1)
                        self.assertIn('1초 후', self.send('!정답 정답함'))
                        self.now += timedelta(seconds=1)
                    self.assertIn('정답!', self.send('!정답 정답함'))

    def test_restart_and_clock_refill_preserve_bonus_until_sixth_question(self):
        self.seed_rank(1)
        self.start(1)
        self.send('!정답 정답함')
        self.now = self.now.replace(hour=18)
        self.start(2)
        self.service = QuizService(self.catalog, self.path, lambda: self.now)
        self.assertIn('120초마다', self.send('!정답 정답함'))
        for number in range(2, 6):
            self.now += timedelta(seconds=400)
            self.assertIn('정답!', self.send('!정답 정답함'))
            if number < 5:
                self.start(number+1)
        self.start(6)
        self.assertIn('정답!', self.send('!정답 정답함'))
        with sqlite3.connect(self.path) as db:
            state = json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0])
        self.assertEqual(state['answer_penalties']['players']['winner'], 60)
        self.assertTrue(state['answer_penalties']['period'].endswith('questions:6'))

    def test_other_player_and_other_room_have_no_initial_penalty(self):
        self.seed_rank(1)
        self.start(1)
        self.send('!정답 정답함')
        self.start(2)
        self.assertIn('120초마다', self.send('!정답 정답함'))
        self.assertIn('정답!', self.send('!정답 정답함', player='p12'))
        for number in range(1, 4):
            self.start(number, room='other')
            self.assertIn('정답!', self.send('!정답 정답함', room='other'))

    def test_rank_change_preserves_each_awarded_increment(self):
        self.seed_rank(6)
        self.start(1)
        self.send('!정답 정답함')
        with sqlite3.connect(self.path) as db:
            # Move this player to fifth, without altering their earned bonus.
            db.execute('UPDATE scores SET points=19550 WHERE room=? AND player=?', (ROOM, 'winner'))
        self.start(2)
        self.assertIn('45초마다', self.send('!정답 정답함'))
        self.now += timedelta(seconds=45)
        self.assertIn('정답!', self.send('!정답 정답함'))
        self.start(3)
        self.assertIn('105초마다', self.send('!정답 정답함'))

    def test_new_base_period_resets_bonus_and_wrong_answers_do_not_increase_it(self):
        self.seed_rank(1)
        self.start(1)
        self.send('!정답 정답함')
        self.start(2)
        self.now += timedelta(seconds=120)
        self.assertIn('틀렸습니다', self.send('!정답 오답'))
        self.assertIn('120초마다', self.send('!정답 정답함'))
        self.now += timedelta(seconds=120)
        self.assertIn('정답!', self.send('!정답 정답함'))
        self.now = self.now.replace(hour=3) + timedelta(days=1)
        self.start(1)
        self.assertIn('정답!', self.send('!정답 정답함'))
