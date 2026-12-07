"""Cumulative answer penalties apply to the actual five-question allocation."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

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

    def test_table_for_zero_to_four_wins_initial_and_retry(self):
        for rank, step in [(1,30),(5,30),(6,15),(10,15),(11,0)]:
            for wins in range(5):
                with self.subTest(rank=rank,wins=wins):
                    self.now=datetime(2026,12,3,16,tzinfo=KST)
                    with sqlite3.connect(self.path) as db:
                        db.execute('DELETE FROM rooms')
                    self.seed_rank(rank)
                    self.start(1)
                    self.save_daily(wins,999)  # Superseded stored bonus is ignored.
                    bonus=wins*step
                    if bonus:
                        self.assertIn(f'{bonus}초 후',self.send('!정답 정답함'))
                        self.now+=timedelta(seconds=bonus-1)
                        self.assertIsNone(self.send('!정답 정답함'))
                        self.now+=timedelta(seconds=1)
                    self.assertIn('틀렸습니다',self.send('!정답 오답'))
                    retry = bonus if bonus else 10
                    if bonus:
                        self.assertIsNone(self.send('!정답 정답함'))
                    else:
                        self.assertIn(f'{retry}초 후',self.send('!정답 정답함'))
                    self.now+=timedelta(seconds=retry-1)
                    self.assertIsNone(self.send('!정답 정답함'))
                    self.now+=timedelta(seconds=1)
                    self.assertIn('정답!',self.send('!정답 정답함'))

    def test_fifth_correct_notifies_once_then_silence_with_or_without_active_question(self):
        self.seed_rank(1)
        self.start(1)
        self.save_daily(4,0)
        self.now+=timedelta(seconds=120)
        reply=self.send('!정답 정답함')
        self.assertIn('✔️ 오늘 정답 5회 완료',reply)
        self.assertNotIn('다음 문제:',reply)
        self.assertIsNone(self.send('!정답 정답함'))
        self.start(2)
        before=self.load_state()
        for command in ('!정답 정답함','!정답 오답','!정답','!정답 '+ 'a'*101):
            self.assertIsNone(self.send(command))
        self.assertEqual(self.load_state(),before)
        with sqlite3.connect(self.path) as db:
            points=db.execute('SELECT points FROM scores WHERE room=? AND player=?',(ROOM,'winner')).fetchone()[0]
        self.assertEqual(points,19901)

    def test_my_score_shows_same_remaining_without_extending_timer(self):
        self.seed_rank(1)
        self.start(1)
        self.save_daily(4,0)
        self.now+=timedelta(seconds=88)
        expected='[나의 퀴즈 점수]\n· 오늘의 정답: 4개\n· 누적 점수: 19900점\n· 적용 쿨타임 : 120초\n· 잔여 쿨타임 : 32초'
        self.assertEqual(self.send('!내점수'),expected)
        self.assertIsNone(self.send('!ㄴㅈㅅ'))
        self.assertEqual(self.send('!정답 정답함'),'· 32초 후 정답 제출이 가능합니다.\n· 점수 및 쿨타임 확인: !내점수')
        self.now+=timedelta(seconds=32)
        self.send('!정답 오답')
        self.assertIn('잔여 쿨타임 : 120초',self.send('!내점수'))
        self.assertIsNone(self.send('!정답 정답함'))

    def test_below_tenth_has_no_cap_or_bonus_even_with_many_daily_wins(self):
        self.seed_rank(11)
        self.start(1)
        self.save_daily(20,999)
        score_reply=self.send('!내점수')
        self.assertIn('적용 쿨타임 : 10초',score_reply)
        self.assertNotIn('(완료)',score_reply)
        self.send('!정답 오답')
        self.now+=timedelta(seconds=7)
        self.assertEqual(self.send('!정답 정답함'),'· 정답 제출은 10초마다 가능합니다.\n· 3초 후 다시 시도해 주세요.')
        self.assertIsNone(self.send('!정답 정답함'))
        self.now+=timedelta(seconds=3)
        reply=self.send('!정답 정답함')
        self.assertIn('정답!',reply)
        self.assertNotIn('오늘 정답 5회 완료',reply)
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],21)

    def test_cap_survives_refills_midnight_restart_and_resets_at_three(self):
        self.seed_rank(1)
        self.start(1)
        self.save_daily(5,0)
        for day,hour in [(3,18),(3,21),(4,0),(4,2)]:
            self.now=datetime(2026,12,day,hour,tzinfo=KST)
            self.service=QuizService(self.catalog,self.path,lambda:self.now)
            self.assertIsNone(self.send('!정답 정답함'))
            self.assertIn('정답 제출 : 오늘 참여 완료',self.send('!내점수'))
        self.now=datetime(2026,12,4,3,tzinfo=KST)
        self.assertIn('정답!',self.send('!정답 정답함'))
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],1)

    def test_fifth_correct_also_reports_completion_when_room_quota_exhausts(self):
        self.seed_rank(1)
        for number in range(1,6):
            self.start(number)
            self.now+=timedelta(seconds=(number-1)*30)
            reply=self.send('!정답 정답함')
        self.assertIn('✔️ 오늘 정답 5회 완료',reply)
        self.assertEqual(len(reply.followups),1)

    def test_rank_changes_recompute_bonus_and_new_top_ten_members_obey_cap(self):
        self.seed_rank(11)
        self.start(1)
        self.save_daily(5,0)
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE scores SET points=19550 WHERE room=? AND player=?',(ROOM,'winner'))
        self.assertIsNone(self.send('!정답 정답함'))
        self.assertIn('(완료)',self.send('!내점수'))

    def test_other_room_is_unrestricted_and_keeps_existing_retry_interval(self):
        for number in range(5):
            self.start(number,room='other')
            self.assertIn('정답!',self.send('!정답 정답함',room='other'))
        self.now=self.now.replace(hour=18)
        self.start(6,room='other')
        self.send('!정답 오답',room='other')
        self.assertIn('10초마다',self.send('!정답 정답함',room='other'))
        self.now+=timedelta(seconds=10)
        self.assertIn('정답!',self.send('!정답 정답함',room='other'))

    def test_concurrent_fifth_answers_award_once_and_then_silence(self):
        from concurrent.futures import ThreadPoolExecutor
        self.seed_rank(1)
        self.start(1)
        self.save_daily(4,0)
        self.now+=timedelta(seconds=120)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(lambda _:self.send('!정답 정답함'),range(2)))
        self.assertEqual(sum(r is None for r in replies),1)
        self.assertEqual(sum(r is not None and '오늘 정답 5회 완료' in r for r in replies),1)
        self.assertEqual(self.load_state()['answer_penalties']['wins']['winner'],5)

    def test_wait_notice_once_per_person_question_persists_restart_and_does_not_block_score_lookup(self):
        self.seed_rank(1)
        self.start(1)
        self.save_daily(4,0)
        self.assertIn('120초 후',self.send('!정답 정답함'))
        self.service=QuizService(self.catalog,self.path,lambda:self.now)
        self.assertIsNone(self.send('!정답 오답'))
        self.assertIn('잔여 쿨타임 : 120초',self.send('!내점수'))
        self.assertIn('정답!',self.send('!정답 정답함',player='p12'))
        self.start(2)
        self.assertIn('120초 후',self.send('!정답 정답함'))
        self.assertIsNone(self.send('!정답 정답함'))
        self.now+=timedelta(seconds=120)
        self.assertIn('정답!',self.send('!정답 정답함'))

    def test_wait_notice_is_independent_per_player_and_webhook_does_not_send_on_repeats(self):
        import bot
        self.seed_rank(1)
        self.start(1)
        self.save_daily(1,0)
        self.assertIn('30초 후',self.send('!정답 오답'))
        self.assertIn('틀렸습니다',self.send('!정답 오답',player='p12'))
        self.assertIn('10초 후',self.send('!정답 정답함',player='p12'))
        self.assertIsNone(self.send('!정답 정답함',player='p12'))
        with patch.object(bot.ship_quiz,'service',return_value=self.service), \
                patch.object(bot.iris_identity,'identity',return_value=('winner','정답자')), \
                patch.object(bot.requests,'post') as post:
            response=bot.app.test_client().post('/webhook',json={'msg':'!ㅈㄷ 정답함','json':{'chat_id':ROOM}})
            self.assertEqual(response.status_code,200)
            post.assert_not_called()

    def test_webhook_sends_nothing_for_capped_answer_and_initial_alias(self):
        import bot
        self.seed_rank(1)
        self.start(1)
        self.save_daily(5,0)
        with patch.object(bot.ship_quiz,'service',return_value=self.service), \
                patch.object(bot.iris_identity,'identity',return_value=('winner','정답자')), \
                patch.object(bot.requests,'post') as post:
            for command in ('!정답 정답함','!ㅈㄷ 정답함'):
                response=bot.app.test_client().post('/webhook',json={'msg':command,'json':{'chat_id':ROOM}})
                self.assertEqual(response.status_code,200)
            post.assert_not_called()
