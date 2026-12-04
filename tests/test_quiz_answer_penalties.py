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

    def save_daily(self, wins, bonus):
        with sqlite3.connect(self.path) as db:
            state = json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0])
            state['answer_penalties'] = dict(version=3, day='2026-12-03',
                players={'winner': bonus}, wins={'winner': wins})
            db.execute('UPDATE rooms SET state=? WHERE room=?',(json.dumps(state),ROOM))

    def load_state(self):
        with sqlite3.connect(self.path) as db:
            return json.loads(db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0])

    def test_daily_table_initial_wait_and_retry_boundaries(self):
        for rank, base, step in [(1,30,20),(2,30,20),(3,30,20),(4,30,20),
                                 (5,30,20),(6,15,5),(10,15,5),(11,15,0)]:
            for wins in (0,5,10,15,20,24):
                with self.subTest(rank=rank,wins=wins):
                    self.now = datetime(2026,12,3,16,tzinfo=KST)
                    with sqlite3.connect(self.path) as db:
                        db.execute('DELETE FROM rooms')
                    self.seed_rank(rank)
                    self.start(1)
                    bonus = step * (min(wins,10) + 2*min(max(wins-10,0),10) + 3*max(wins-20,0))
                    self.save_daily(wins,bonus)
                    if bonus:
                        expected=f'오늘 퀴즈 {wins}문제를 맞히셨습니다.\n{bonus}초 후 정답 제출이 가능합니다.'
                        self.assertEqual(self.send('!정답 정답함'),expected)
                        self.assertEqual(self.load_state()['active']['wrong'],0)
                        self.now += timedelta(seconds=bonus-1)
                        self.assertIn('1초 후',self.send('!정답 정답함'))
                        self.now += timedelta(seconds=1)
                    self.assertIn('틀렸습니다',self.send('!정답 오답'))
                    seconds=base+bonus
                    self.assertIn(f'{seconds}초 후',self.send('!정답 정답함'))
                    self.now += timedelta(seconds=seconds-1)
                    self.assertIn('1초 후',self.send('!정답 정답함'))
                    self.now += timedelta(seconds=1)
                    self.assertIn('정답!',self.send('!정답 정답함'))

    def test_eleven_and_twenty_one_start_higher_increment_without_resetting_existing_totals(self):
        for rank, initial, at_eleven, at_twenty_one in [(1,200,240,660),(6,50,60,165),(11,0,0,0)]:
            with self.subTest(rank=rank):
                self.seed_rank(rank)
                with sqlite3.connect(self.path) as db:
                    db.execute('DELETE FROM rooms')
                for previous, bonus, expected in [(9,initial- (20 if rank==1 else 5 if rank==6 else 0),initial),
                                                   (10,initial,at_eleven),
                                                   (20,initial*3,at_twenty_one)]:
                    with sqlite3.connect(self.path) as db:
                        db.execute('DELETE FROM rooms')
                    self.start(1)
                    self.save_daily(previous,bonus)
                    self.now += timedelta(seconds=bonus)
                    self.assertIn('정답!',self.send('!정답 정답함'))
                    saved=self.load_state()['answer_penalties']
                    self.assertEqual(saved['wins']['winner'],previous+1)
                    self.assertEqual(saved['players']['winner'],expected)

    def test_requested_message_examples(self):
        for rank,wins,seconds in [(1,11,240),(2,18,520),(4,5,100),(5,14,360),(6,10,50),(11,20,0)]:
            with self.subTest(rank=rank):
                self.seed_rank(rank)
                self.start(1)
                self.save_daily(wins,seconds)
                reply=self.send('!정답 정답함')
                if seconds:
                    self.assertEqual(reply,f'오늘 퀴즈 {wins}문제를 맞히셨습니다.\n{seconds}초 후 정답 제출이 가능합니다.')
                else:
                    self.assertIn('정답!',reply)
                with sqlite3.connect(self.path) as db:
                    db.execute('DELETE FROM rooms')

    def test_wins_survive_five_question_boundary_fifteen_refills_midnight_and_restart(self):
        self.now = datetime(2026,12,3,3,tzinfo=KST)
        self.seed_rank(1)
        for number in range(1,6):
            self.start(number)
            self.now += timedelta(seconds=(number-1)*20)
            self.assertIn('정답!',self.send('!정답 정답함'))
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],5)
        for hour,day in [(15,3),(18,3),(21,3),(0,4)]:
            self.now=datetime(2026,12,day,hour,tzinfo=KST)
            self.start(hour)
            self.service=QuizService(self.catalog,self.path,lambda:self.now)
            previous=self.load_state()['answer_penalties']['wins']['winner']
            self.assertIn(f'{previous*20}초 후',self.send('!정답 정답함'))
            self.now+=timedelta(seconds=previous*20)
            self.assertIn('정답!',self.send('!정답 정답함'))
        self.now=datetime(2026,12,4,3,tzinfo=KST)
        self.start(1)
        self.assertIn('정답!',self.send('!정답 정답함'))
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],1)
        self.assertEqual(self.load_state()['answer_penalties']['players']['winner'],20)

    def test_reset_at_three_applies_even_to_problem_started_before_three(self):
        self.now=datetime(2026,12,4,2,59,tzinfo=KST)
        self.seed_rank(1)
        self.start(1)
        self.save_daily(24,480)
        self.assertIn('480초 후',self.send('!정답 정답함'))
        self.now=datetime(2026,12,4,3,tzinfo=KST)
        self.assertIn('정답!',self.send('!정답 정답함'))
        self.assertEqual(self.load_state()['answer_penalties']['day'],'2026-12-04')

    def test_zero_wins_and_other_rooms_have_no_initial_wait(self):
        self.seed_rank(1)
        self.start(1)
        self.assertIn('정답!',self.send('!정답 정답함'))
        self.start(2)
        self.assertIn('20초 후',self.send('!정답 정답함'))
        self.assertIn('정답!',self.send('!정답 정답함',player='p12'))
        self.seed_rank(1,room='other')
        for number in range(3):
            self.start(number,room='other')
            self.assertIn('정답!',self.send('!정답 정답함',room='other'))

    def test_legacy_batch_bonus_is_not_treated_as_full_day_history(self):
        self.seed_rank(1)
        self.start(1)
        with sqlite3.connect(self.path) as db:
            state=self.load_state()
            state['answer_penalties']=dict(version=2,period='2026-12-03:15:questions:1',players={'winner':120})
            db.execute('UPDATE rooms SET state=? WHERE room=?',(json.dumps(state),ROOM))
        self.assertIn('정답!',self.send('!정답 정답함'))
        self.assertEqual(self.load_state()['count'],1)
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],1)

    def test_remaining_wait_is_measured_from_issue_and_wrong_attempt_separately(self):
        self.seed_rank(1)
        self.start(1)
        self.save_daily(5,100)
        self.now+=timedelta(seconds=95)
        self.assertIn('5초 후',self.send('!정답 정답함'))
        self.send('!퀴즈')
        self.now+=timedelta(seconds=5)
        self.assertIn('틀렸습니다',self.send('!정답 오답'))
        self.assertIn('130초 후',self.send('!정답 정답함'))
        self.now+=timedelta(seconds=130)
        self.assertIn('정답!',self.send('!정답 정답함'))
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],6)
