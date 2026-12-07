"""Personal quiz totals use authenticated identity and the 03:00 KST day."""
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


class MyScoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'quiz.sqlite3'
        self.now = datetime(2026,12,4,16,tzinfo=KST)
        self.catalog = Mock(answers={normalize('정답함'): {1}}, details={})
        self.catalog.choose.return_value = dict(sid=1,family=1,name='정답함',kind='구축',
            nation='일본',stage='미개장',stats={},equipment=[],helpers=[])
        self.service = QuizService(self.catalog,self.path,lambda:self.now)

    def send(self, command, room=ROOM, player='me'):
        return self.service.handle(command,room,player,'닉네임')

    def seed(self):
        state=dict(period='2026-12-04:15',day='2026-12-04',count=5,active=None,recent=[],
            answer_penalties=dict(version=3,day='2026-12-04',players={'me':100},wins={'me':5}))
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO rooms VALUES (?,?)',(ROOM,json.dumps(state)))
            db.executemany('INSERT INTO scores VALUES (?,?,?,?)',
                [(ROOM,'me','닉네임',120),(ROOM,'other','다른사람',999),('other','me','닉네임',40)])

    def test_requested_exact_format_existing_daily_data_and_user_room_scope(self):
        self.seed()
        expected='[나의 퀴즈 점수]\n· 오늘의 정답: 5개(완료)\n· 누적 점수: 120점\n· 정답 제출 : 오늘 참여 완료'
        self.assertEqual(self.send('!내점수'),expected)
        self.assertIsNone(self.send('!ㄵㅅ'))
        self.now+=timedelta(seconds=30)
        self.assertEqual(self.send('!ㄴㅈㅅ'),expected)
        self.assertEqual(self.send('!내점수',player='new'),
                         '[나의 퀴즈 점수]\n· 오늘의 정답: 0개\n· 누적 점수: 0점\n· 적용 쿨타임 : 10초')
        self.assertIn('누적 점수: 40점',self.send('!내점수',room='other'))
        self.now+=timedelta(seconds=30)
        self.assertEqual(self.send('!내점수 other'),expected)
        self.service=QuizService(self.catalog,self.path,lambda:self.now)
        self.assertIsNone(self.send('!내점수'))
        self.now+=timedelta(seconds=30)
        self.assertEqual(self.send('!내점수'),expected)

    def test_zero_correct_shows_ten_seconds_and_remaining_only_for_active_question(self):
        reply=self.send('!내점수')
        self.assertIn('적용 쿨타임 : 10초',reply)
        self.assertNotIn('잔여 쿨타임',reply)
        self.now+=timedelta(seconds=30)
        self.send('!퀴즈')
        reply=self.send('!내점수')
        self.assertIn('적용 쿨타임 : 10초',reply)
        self.assertIn('잔여 쿨타임 : 0초',reply)
        self.now+=timedelta(seconds=30)
        self.send('!정답 오답')
        self.assertIn('잔여 쿨타임 : 10초',self.send('!내점수'))
        self.assertIn('정답!',self.send('!정답 정답함',player='another'))
        self.now+=timedelta(seconds=30)
        self.assertNotIn('잔여 쿨타임',self.send('!내점수'))

    def test_daily_count_survives_midnight_and_resets_at_three_not_total(self):
        self.seed()
        for hour,minute in [(0,0),(2,59)]:
            self.now=datetime(2026,12,5,hour,minute,tzinfo=KST)
            self.assertIn('오늘의 정답: 5개',self.send('!내점수'))
        self.now=datetime(2026,12,5,3,tzinfo=KST)
        reply=self.send('!내점수')
        self.assertIn('오늘의 정답: 0개',reply)
        self.assertIn('누적 점수: 120점',reply)

    def test_other_rooms_also_count_new_correct_answers_without_applying_penalty(self):
        for number in range(3):
            self.send('!퀴즈',room='other')
            self.assertIn('정답!',self.send('!정답 정답함',room='other'))
            self.send('!정답 정답함',room='other')
        self.assertEqual(self.send('!내점수',room='other'),
                         '[나의 퀴즈 점수]\n· 오늘의 정답: 3개\n· 누적 점수: 3점\n· 적용 쿨타임 : 10초')
        self.assertIn('오늘의 정답: 0개',self.send('!내점수'))

    def test_score_query_does_not_consume_quiz_or_answer_attempt(self):
        self.send('!퀴즈')
        with sqlite3.connect(self.path) as db:
            before=db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0]
        self.send('!내점수')
        self.send('!내점수')
        with sqlite3.connect(self.path) as db:
            after=db.execute('SELECT state FROM rooms WHERE room=?',(ROOM,)).fetchone()[0]
        self.assertEqual(before,after)
        for player in ('','name:닉네임'):
            self.assertIn('참가자 정보를 확인할 수 없어',self.send('!내점수',player=player))

    def test_thirty_second_limit_is_shared_by_aliases_scoped_and_survives_restart(self):
        self.assertIn('[나의 퀴즈 점수]',self.send('!내점수'))
        self.now+=timedelta(seconds=29)
        self.assertIsNone(self.send('!ㄴㅈㅅ'))
        self.assertIn('[나의 퀴즈 점수]',self.send('!ㄵㅅ',room='other'))
        self.assertIn('[나의 퀴즈 점수]',self.send('!내점수',player='another'))
        self.service=QuizService(self.catalog,self.path,lambda:self.now)
        self.assertIsNone(self.send('!ㄵㅅ'))
        self.now+=timedelta(seconds=1)
        self.assertIn('[나의 퀴즈 점수]',self.send('!ㄴㅈㅅ'))
        self.assertIsNone(self.send('!내점수'))
        self.now+=timedelta(seconds=30)
        self.assertIn('[나의 퀴즈 점수]',self.send('!ㄵㅅ'))

    def test_simultaneous_aliases_send_one_reply_and_webhook_is_silent_during_limit(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(self.send,('!ㄴㅈㅅ','!ㄵㅅ')))
        self.assertEqual(sum(r is None for r in replies),1)
        import bot
        with patch.object(bot.ship_quiz,'service',return_value=self.service), \
                patch.object(bot.iris_identity,'identity',return_value=('me','닉네임')), \
                patch.object(bot.requests,'post') as post:
            response=bot.app.test_client().post('/webhook',json={'msg':'!내점수','json':{'chat_id':ROOM}})
        self.assertEqual(response.status_code,200)
        post.assert_not_called()

    def test_exhaustion_hint_and_actual_webhook(self):
        self.seed()
        self.assertTrue(self.send('!퀴즈').endswith('✔️ 나의 점수 보기: !내점수'))
        import bot
        with patch.object(bot.ship_quiz,'service',return_value=self.service), \
                patch.object(bot.iris_identity,'identity',return_value=('me','닉네임')), \
                patch.object(bot.requests,'post') as post:
            response=bot.app.test_client().post('/webhook',json={
                'msg':'!ㄴㅈㅅ','json':{'chat_id':ROOM}})
        self.assertEqual(response.status_code,200)
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs['json']['data'],
                         '[나의 퀴즈 점수]\n· 오늘의 정답: 5개(완료)\n· 누적 점수: 120점\n· 정답 제출 : 오늘 참여 완료')
        self.assertIn('!내점수',bot.COMMANDS['!도움말'])
