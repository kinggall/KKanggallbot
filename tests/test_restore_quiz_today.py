from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from equipment_lookup import normalize
from scripts.restore_quiz_today import reconstruct, replacement, apply, snapshot, read_logs
from ship_quiz import KST, RANKED_COOLDOWN_ROOM_ID as ROOM


def log(i, user, message, stamp=None):
    return dict(id=str(i),user_id=str(user),message=message,created_at=stamp or 1000+i)


def correct(name, points):
    return f'🎉 {name}님 정답!\n정답: 정답함\n\n+1점 · 누적 {points}점\n다음 문제: !퀴즈'


class RestoreTodayTests(unittest.TestCase):
    def test_log_query_paginates_with_stable_time_and_id_and_requires_prior_history(self):
        rows=[log(1,'10','a',100),log(2,'10','b',100)]
        with patch('scripts.restore_quiz_today.query',side_effect=[[{'id':'old'}],rows,[]]) as query:
            self.assertEqual(read_logs('http://local',ROOM,100,200),rows)
            self.assertEqual(query.call_args_list[-1].args[2][-3:],[100,100,2])
            self.assertIn('message,v,type,created_at',query.call_args_list[1].args[1])
        with patch('scripts.restore_quiz_today.query',return_value=[]),self.assertRaises(ValueError):
            read_logs('http://local',ROOM,100,200)

    def test_only_bot_confirmations_and_duplicate_awards_not_attempts(self):
        rows=[log(1,'10','!정답 별명'),log(2,'bot',correct('가',11)),
              log(3,'other',correct('가',99)),log(4,'bot',correct('가',11)),
              log(5,'10','!정답 정답함'),log(6,'bot',correct('가',12))]
        counts,bonus=reconstruct(rows+[rows[-1]],'bot',[('10','가',12)],{normalize('정답함'):{1},normalize('별명'):{1}})
        self.assertEqual(counts,{'10':2})
        self.assertEqual(bonus,{'10':60})

    def test_restored_bonus_uses_current_rank_with_ties(self):
        # Player X wins from sixth (5s) into a tie at fifth (20s).
        scores=[('1','가',20),('2','나',19),('3','다',18),('4','라',17),('5','마',12),('6','X',12)]
        rows=[log(1,'bot',correct('X',11)),log(2,'bot',correct('X',12))]
        counts,bonus=reconstruct(rows,'bot',scores,{})
        self.assertEqual(counts,{'6':2})
        self.assertEqual(bonus,{'6':60})

    def test_recovery_uses_current_flat_bonus_without_truncating_historical_wins(self):
        rows=[log(n,'bot',correct('X',n)) for n in range(1,25)]
        for others, expected in [([],720),
                ([(str(n),f'상위{n}',1000+n) for n in range(1,6)],360)]:
            with self.subTest(expected=expected):
                counts,bonus=reconstruct(rows,'bot',[*others,('x','X',24)],{})
                self.assertEqual(counts,{'x':24})
                self.assertEqual(bonus,{'x':expected})

    def test_duplicate_nickname_requires_matching_answer_identity(self):
        scores=[('10','같은닉',5),('11','같은닉',5)]
        with self.assertRaises(ValueError):
            reconstruct([log(2,'bot',correct('같은닉',5))],'bot',scores,{})
        rows=[log(1,'10','!정답 별명'),log(2,'bot',correct('같은닉',5))]
        counts,_=reconstruct(rows,'bot',scores,{normalize('정답함'):{1},normalize('별명'):{1}})
        self.assertEqual(counts,{'10':1})

    def test_new_completion_notice_is_accepted_as_a_single_award(self):
        message=correct('가',5).replace('\n다음 문제: !퀴즈','\n✔️ 오늘 정답 5회 완료')
        counts,bonus=reconstruct([log(1,'bot',message)],'bot',[('10','가',5)],{})
        self.assertEqual(counts,{'10':1})
        self.assertEqual(bonus,{'10':30})

    def test_missing_gap_and_mismatched_scores_abort(self):
        for rows,points in [([],5),([log(1,'bot',correct('가',5))],6),
                            ([log(1,'bot',correct('가',3)),log(2,'bot',correct('가',5))],5)]:
            with self.subTest(points=points,rows=len(rows)),self.assertRaises(ValueError):
                reconstruct(rows,'bot',[('10','가',points)],{})

    def test_replacement_is_absolute_idempotent_preserves_other_state(self):
        state=dict(count=5,active={'number':5},personal_starts={'players':{'10':2}},
                   answer_penalties=dict(version=3,day='2026-12-04',wins={'10':2},players={'10':60}))
        out=replacement(json.dumps(state),ROOM,'2026-12-04',{'10':5},{'10':100})
        self.assertEqual(out['count'],5)
        self.assertEqual(out['active'],state['active'])
        self.assertEqual(out['personal_starts'],state['personal_starts'])
        self.assertEqual(out['answer_penalties']['wins']['10'],5)
        self.assertEqual(replacement(json.dumps(out),ROOM,'2026-12-04',{'10':5},{'10':100}),out)
        with self.assertRaises(ValueError):
            replacement(json.dumps(out),ROOM,'2026-12-04',{'10':4},{'10':80})

    def test_apply_backups_no_score_change_and_rejects_stale_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path=(Path(folder)/'quiz.sqlite3').resolve()
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE rooms (room TEXT PRIMARY KEY,state TEXT)')
                db.execute('CREATE TABLE scores (room TEXT,player TEXT,name TEXT,points INTEGER)')
                db.execute('INSERT INTO rooms VALUES (?,?)',(ROOM,json.dumps({'count':4,'active':None})))
                db.execute('INSERT INTO scores VALUES (?,?,?,?)',(ROOM,'10','가',120))
            raw,scores=snapshot(path,ROOM)
            updated=replacement(raw,ROOM,'2026-12-04',{'10':5},{'10':100})
            with patch('scripts.restore_quiz_today.datetime') as clock:
                clock.now.return_value=datetime(2026,12,4,20,tzinfo=KST)
                backup=apply(path,ROOM,raw,scores,updated,'2026-12-04')
                with self.assertRaises(ValueError):
                    apply(path,ROOM,raw,scores,updated,'2026-12-04')
            self.assertTrue(backup.is_file())
            self.assertEqual(snapshot(path,ROOM)[1],scores)
            self.assertEqual(json.loads(snapshot(backup,ROOM)[0]),json.loads(raw))
