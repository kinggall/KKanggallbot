"""Offline ship-family quiz with transactional, room-local persistent state."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import combinations
import csv
import json
import math
from pathlib import Path
import random
import sqlite3
import unicodedata

import quiz_finale
from equipment_lookup import normalize
from initial_equipment import InitialEquipmentCatalog

ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))  # Windows does not require a tzdata install.
NATIONS = {1: '일본', 2: '독일', 3: '이탈리아', 4: '미국', 5: '영국',
           6: '프랑스', 7: '소련', 8: '태국', 9: '노르웨이', 10: '스웨덴',
           11: '네덜란드', 12: '호주'}
STATS = [('火力最大', '화력'), ('雷装最大', '뇌장'), ('対空最大', '대공'),
         ('装甲最大', '장갑'), ('運初期', '운'), ('耐久初期', '내구')]
COMMANDS = {'!보너스퀴즈', '!퀴즈', '!정답', '!퀴즈점수', '!퀴즈순위', '!퀴즈랭킹', '!내점수', '!ㄵㅅ', '!ㄴㅈㅅ'}
RANKED_COOLDOWN_ROOM = '칸코레 진수부에 어서오세요'
RANKED_COOLDOWN_ROOM_ID = '18182686594126049'
PERSONAL_START_ROOM_ID = '18182686594126049'  # 칸코레 진수부에 어서오세요


def answer_rank(db, room, player):
    if str(room) != RANKED_COOLDOWN_ROOM_ID:
        return None
    score = db.execute('SELECT points FROM scores WHERE room=? AND player=?', (room, player)).fetchone()
    if not score or score[0] <= 0:
        return None
    # Competition ranking: ties share a rank (1, 1, 3), scoped to this room.
    return 1 + db.execute('SELECT COUNT(*) FROM scores WHERE room=? AND points>?', (room, score[0])).fetchone()[0]


def answer_penalty_step(rank):
    return 30 if rank is not None and rank <= 5 else 15 if rank is not None and rank <= 10 else 0


def answer_cooldown(db, room, player, room_name, bonus=0):
    if str(room) != RANKED_COOLDOWN_ROOM_ID:
        return 10
    return bonus if bonus > 0 and answer_penalty_step(answer_rank(db, room, player)) else 10


def answer_complete(rank, wins):
    return rank is not None and rank <= 10 and wins >= 5


def answer_wait(active, player, timestamp, bonus, retry_seconds):
    if not active:
        return 0
    last = active.get('cooldowns', {}).get(player)
    since = last if last is not None else active.get('issued_at', timestamp)
    seconds = retry_seconds if last is not None else bonus
    return max(0, math.ceil(seconds - (timestamp - since)))


def answer_day(now):
    return (now.astimezone(KST) - timedelta(hours=3)).date().isoformat()


SPEEDS = {0:'육상', 5:'저속', 10:'고속', 15:'고속+', 20:'최속'}
QUIZ_TYPES = {
    1: '해방', 2: '구축',
    3: '경순', 4: '경순', 21: '경순',
    5: '중순', 6: '중순',
    7: '항모', 11: '항모', 18: '항모',
    8: '전함', 9: '전함', 10: '전함', 12: '전함',
    13: '잠수', 14: '잠수',
}


def quiz_type(ship_type):
    return QUIZ_TYPES.get(ship_type, '기타함종')


def quota_period(now):
    shifted = now.astimezone(KST) - timedelta(hours=3)
    return f"{shifted.date().isoformat()}:{'03' if shifted.hour < 12 else '15'}"


HOT_TIME_HOURS = (18, 21, 24)


def quota_limit(now):
    local = now.astimezone(KST)
    if quota_period(local).endswith(':03'):
        return 5
    hour = local.hour if local.hour >= 15 else local.hour + 24
    return 5 + 5 * sum(hour >= refill for refill in HOT_TIME_HOURS)


def personal_start_period(now, issued_count):
    """Charge the next issue to its actual five-question allocation."""
    first = 1 + 5 * (issued_count // 5)
    return f'{quota_period(now)}:questions:{first}', 3


def stage_label(row):
    if row.get('艦名', '').endswith(('改偵', '改補', '改襲', '改哨')):
        return '개1'
    stage = int(row['改装段階'])
    return '미개장' if stage == 0 else '개1' if stage == 1 else '개2 이상'


def initials(name):
    return ''.join('ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'[(ord(c)-0xAC00)//588]
                   if '가' <= c <= '힣' else c for c in name)


class QuizCatalog:
    def __init__(self, root=ROOT):
        meta = json.loads((root/'data/fit_metadata.json').read_text())['ships']
        labels = json.loads((root/'data/quests.json').read_text())['labels']['ships']
        aliases = json.loads((root/'data/ship_aliases.json').read_text())
        classes = json.loads((root/'data/quiz_ship_classes.json').read_text())['classes']
        speed_data = json.loads((root/'data/quiz_ship_speeds.json').read_text())
        if speed_data.get('schema') != 1:
            raise ValueError('Invalid quiz speed data')
        speeds = speed_data['speeds']
        self.answers = defaultdict(set)
        self.names = {}
        with (root/'ships.csv').open(encoding='cp932', newline='') as stream:
            ships = {int(r['艦船ID']): r for r in csv.DictReader(stream) if r['艦船ID'] in meta}
        translations = {}
        path = root/'data/ship-ko.json'
        if path.exists():
            translations.update(json.loads(path.read_text(encoding='utf-8-sig')).get('ship', {}))
        translations.update(json.loads((root/'data/ship_name_overrides.json').read_text()))
        from development import translated_ship_name
        for sid, row in ships.items():
            base = meta[str(sid)]['base']
            jp = row['艦名']
            name = labels.get(str(sid), translated_ship_name(jp, translations))
            self.names[sid] = name
            for answer in [jp, name, *aliases.get(jp, [])]:
                self.answers[normalize(answer)].add(base)
                if name.endswith('개') and answer == name:
                    self.answers[normalize(name+'1')].add(base)
        helper_items = defaultdict(set)
        upgrades = json.loads((root/'data/equipment_upgrades.json').read_text(encoding='utf-8-sig'))
        for row in upgrades:
            for route in row['improvement']:
                for helper in route['helpers']:
                    if helper['days']:
                        for sid in helper['ship_ids']:
                            helper_items[sid].add(row['eq_id'])
        equipment = InitialEquipmentCatalog(root)
        candidates = []
        for sid, row in ships.items():
            info = meta[str(sid)]
            entries = equipment.starting_items(row)
            base_name = self.names.get(info['base'], self.names[sid])
            try:
                stats = {label: int(row[field]) for field, label in STATS if int(row[field]) > 0}
                luck = int(row['運初期'])
                hp = int(row['耐久初期'])
                stage = stage_label(row)
                slots = [int(row[f'搭載機数{i}']) for i in range(1,int(row['スロット数'])+1)]
            except ValueError:
                continue
            ship_class = classes.get(str(info['ship_class']))
            candidates.append(dict(sid=sid, family=info['base'], name=self.names[sid],
                base_name=base_name, nation=NATIONS.get(info['nationality'],'미확인'),
                kind=quiz_type(info['type']), stage=stage, stats=stats, luck=luck,
                hp=hp, speed=SPEEDS.get(speeds.get(str(sid))),
                class_hint=ship_class if info['type'] in (1,2) else None, slots=slots,
                equipment=[equipment.equipment.items[entry[0]]['name'] + (f' ★{entry[1]}' if entry[1] else '')
                           for entry in entries if entry is not None],
                equipment_unknown=None in entries,
                helpers=[equipment.equipment.items[i]['name'] for i in sorted(helper_items[sid])]))
        # Shared starting clues are allowed; subsequent hints narrow the answer.
        self.questions = []
        self.details = {q['sid']:q for q in candidates}
        for q in candidates:
            for pair in combinations(q['stats'], 2):
                self.questions.append({**q, 'stats': {label:q['stats'][label] for label in pair}})
        if not self.questions:
            raise ValueError('No eligible ship quiz questions')

    def choose(self, recent):
        pool = [q for q in self.questions if q['family'] not in recent] or self.questions
        families = sorted({q['family'] for q in pool})
        family = random.choice(families)
        return dict(random.choice([q for q in pool if q['family'] == family]))


def render(active):
    q = active['question']
    nation = '일본' if q['nation'] == '일본' else '해외'
    title = '[칸무스 퀴즈 · 피버타임]' if active.get('fever') else '[칸무스 보너스 퀴즈]' if active.get('bonus') else f"[칸무스 퀴즈 · {active['number']}/{active.get('limit',10)}]"
    lines = [title, '',
             f"· ({q['stage']}) 함종: {q['kind']} / 국적: {nation}"]
    equipment = ' / '.join(q['equipment'])
    if q.get('equipment_unknown'):
        equipment += ' / 일부 미확인' if equipment else '미확인'
    lines += ['', '💡 초기 장비: ' + (equipment or '없음')]
    wrong = active['wrong']
    if wrong >= 3:
        if q['kind'] in ('구축','해방'):
            lines += ['💡 함급: ' + (q.get('class_hint') or '미확인').split('(특',1)[0]]
        elif 'slots' in q:
            slots = q['slots']
            lines += ['💡 함재기 슬롯: ' + (' / '.join(map(str, slots)) if slots else '없음')]
    if wrong >= 5:
        lines += ['💡 개수 2번함 담당: ' + (' / '.join(q['helpers'][:3]) or '등록된 장비 없음')]
    if wrong >= 7:
        lines += ['💡 스탯: ' + ' / '.join(f'{k}: {v}' for k,v in q['stats'].items())]
    if wrong >= 10:
        if any('가'<=c<='힣' for c in q['base_name']):
            lines += ['💡 초성: ' + initials(q['base_name'])]
        else:
            latin = unicodedata.normalize('NFKD',q['base_name'])
            first = next((c.upper() for c in latin if c.isascii() and c.isalpha()),'')
            lines += ['💡 첫 알파벳: ' + (first or '미확인')]
    lines += ['', f'누적 오답: {wrong}회']
    return '\n'.join(lines)


class QuizReply(str):
    """Primary text plus ordered follow-up messages, without shared pending state."""
    def __new__(cls, text, followups=()):
        value = super().__new__(cls, text)
        value.followups = tuple(followups)
        return value


def next_quiz_hour(when):
    local = when.astimezone(KST)
    for hour in (3, 15, *HOT_TIME_HOURS):
        candidate = local.replace(hour=hour % 24, minute=0, second=0, microsecond=0)
        if hour == 24:
            candidate += timedelta(days=1)
        if candidate > local:
            return f'{hour:02d}'
    return '03'


def ranking_text(db, room):
    rows = db.execute('SELECT name,points FROM scores WHERE room=? ORDER BY points DESC,name,player LIMIT 20', (room,)).fetchall()
    lines, previous, rank = [], None, 0
    for i, (name, points) in enumerate(rows, 1):
        if points != previous:
            rank = i
        lines.append(f'{rank}. {name} · {points}점')
        previous = points
    return '[칸무스 퀴즈 순위]\n\n' + ('\n'.join(lines) or '아직 정답자가 없습니다.')


class QuizService:
    def __init__(self, catalog, database, now=None):
        self.catalog, self.database = catalog, Path(database)
        self.now = now or (lambda: datetime.now(KST))
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database)) as db, db:
            quiz_finale.initialize(db)
            db.execute('CREATE TABLE IF NOT EXISTS rooms (room TEXT PRIMARY KEY, state TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS scores (room TEXT, player TEXT, name TEXT, points INTEGER, PRIMARY KEY(room,player))')
            db.execute('CREATE TABLE IF NOT EXISTS score_query_times (room TEXT, player TEXT, last_at REAL NOT NULL, PRIMARY KEY(room,player))')

    def handle(self, message, room, player='', name='', room_name=None, *, bot_id=None):
        command, _, argument = message.strip().partition(' ')
        if command not in COMMANDS:
            return None
        if command == '!보너스퀴즈' and (not str(bot_id or '').isdecimal() or int(bot_id) == 0 or str(player) != str(bot_id)):
            return None
        if room is None or not str(room).strip():
            return '채팅방 정보를 확인할 수 없습니다.'
        room = str(room)
        with closing(sqlite3.connect(self.database, timeout=15)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state FROM rooms WHERE room=?', (room,)).fetchone()
            state = json.loads(row[0]) if row else {'day':'', 'count':0, 'active':None, 'recent':[]}
            title = str(room_name if room_name is not None else room if room == RANKED_COOLDOWN_ROOM else '').strip()
            if title and not title.isdecimal():
                state['room_name'] = title
            now = self.now().astimezone(KST)
            period = quota_period(now)
            if state['active']:
                state['active'].setdefault('quota_period', state.get('period',period))
                state['active'].setdefault('limit',max(10,state['active']['number']))
            if 'period' not in state:
                # Preserve today's existing quota during deployment migration.
                if state.get('day') not in {now.date().isoformat(), period[:10]}:
                    state['count'] = 0
                state['period'] = period
            elif state['period'] != period:
                state['period'], state['count'] = period, 0
            state['day'] = now.date().isoformat()
            if state['active']:
                if state['active']['quota_period'] == period:
                    state['active']['limit'] = max(state['active']['number'],quota_limit(now))
                question = state['active']['question']
                detail = getattr(self.catalog,'details',{}).get(question['sid'])
                if detail:
                    for field in ('class_hint','slots'):
                        question.setdefault(field,detail[field])
            # 03:00/15:00 reset only quota, never an active question or scores.
            display_name = ' '.join(str(name or '').split())[:100]
            if display_name == '참가자':
                display_name = ''
            if player and display_name:
                db.execute('UPDATE scores SET name=? WHERE room=? AND player=?', (display_name,room,str(player)))
            if not display_name:
                saved = db.execute('SELECT name FROM scores WHERE room=? AND player=?', (room,str(player or ''))).fetchone()
                display_name = saved[0] if saved else '참가자'
            if room == RANKED_COOLDOWN_ROOM_ID:
                penalties = state.get('answer_penalties', {})
                day = answer_day(now)
                if penalties.get('version') != 3 or penalties.get('day') != day:
                    # Older batch records cannot reconstruct a full day's wins.
                    state['answer_penalties'] = {'version': 3, 'day': day, 'players': {}, 'wins': {}}
                if state['active']:
                    state['active'].setdefault('issued_at', now.timestamp())
            else:
                daily = state.get('daily_answers', {})
                day = answer_day(now)
                if daily.get('day') != day:
                    state['daily_answers'] = {'day': day, 'wins': {}}
            reply = self.dispatch(db, command, argument.strip(), room, str(player or ''), display_name, state, now)
            db.execute('INSERT INTO rooms VALUES (?,?) ON CONFLICT(room) DO UPDATE SET state=excluded.state',
                       (room, json.dumps(state, ensure_ascii=False)))
            return reply

    def dispatch(self, db, command, answer, room, player, name, state, now=None):
        now = now or self.now()
        active = state['active']
        fixed = quiz_finale.leaders(db, room, now)
        finale = room == quiz_finale.ROOM and now >= quiz_finale.START
        fever = finale and (now < quiz_finale.END or bool(active))
        if command in ('!퀴즈점수', '!퀴즈순위', '!퀴즈랭킹'):
            text = ranking_text(db, room)
            return quiz_finale.final_ranking(text) if finale and now >= quiz_finale.END and not active else text
        if command in ('!내점수', '!ㄵㅅ', '!ㄴㅈㅅ'):
            if not player or player.startswith('name:'):
                return '참가자 정보를 확인할 수 없어 나의 점수를 조회하지 못했습니다.'
            timestamp = now.timestamp()
            previous = db.execute('SELECT last_at FROM score_query_times WHERE room=? AND player=?', (room, player)).fetchone()
            if previous is not None and timestamp - previous[0] < 30:
                return None
            db.execute('INSERT INTO score_query_times VALUES (?,?,?) ON CONFLICT(room,player) DO UPDATE SET last_at=excluded.last_at',
                       (room, player, timestamp))
            daily = state.get('answer_penalties' if room == RANKED_COOLDOWN_ROOM_ID else 'daily_answers', {})
            wins = daily.get('wins', {}).get(player, 0)
            score = db.execute('SELECT points FROM scores WHERE room=? AND player=?', (room, player)).fetchone()
            rank = answer_rank(db, room, player)
            complete = answer_complete(rank, wins) and not finale
            bonus = 0 if fever else answer_penalty_step(rank) * wins
            lines = ['[나의 퀴즈 점수]', f"· 오늘의 정답: {wins}개" + ('(완료)' if complete else ''),
                     f'· 누적 점수: {score[0] if score else 0}점']
            if complete:
                lines.append('· 정답 제출 : 오늘 참여 완료')
            else:
                seconds = 0 if fever else answer_cooldown(db, room, player, state.get('room_name', ''), bonus)
                lines.append(f'· 적용 쿨타임 : {seconds}초')
                if active:
                    remaining = answer_wait(active, player, now.timestamp(), bonus, seconds)
                    lines.append(f'· 잔여 쿨타임 : {remaining}초')
            return '\n'.join(lines)
        if command in ('!퀴즈', '!보너스퀴즈'):
            if active:
                return render(active)
            if finale and now >= quiz_finale.END:
                return '시즌1이 종료되었습니다.'
            limit = quota_limit(now)
            bonus_question = command == '!보너스퀴즈'
            if not fever and not bonus_question and state['count'] >= limit:
                return (f'✔️ 퀴즈 {limit}회를 모두 사용했습니다.\n✔️ 연습전 시간에 초기화됩니다.\n'
                        '✔️ 핫타임에 5회씩 추가됩니다.\n'
                        '    (18·21·24시에 각 5회 추가)\n'
                        '✔️ 나의 점수 보기: !내점수')
            usage = None
            if not fever and not bonus_question and room == PERSONAL_START_ROOM_ID:
                if not player or player.startswith('name:'):
                    return '참가자 정보를 확인할 수 없어 새 문제를 출제하지 못했습니다.'
                period, personal_limit = personal_start_period(now, state['count'])
                usage = state.get('personal_starts', {})
                if usage.get('period') != period:
                    usage = {'period': period, 'players': {}}
                used = usage['players'].get(player, 0)
                if used >= personal_limit:
                    return f'✔️ 개인 출제 횟수({personal_limit}회) 소진'
            question = self.catalog.choose(state['recent'])
            if usage is not None:
                usage['players'][player] = used + 1
                state['personal_starts'] = usage
            if not fever and not bonus_question:
                state['count'] += 1
            state['recent'] = [*state['recent'], question['family']][-30:]
            state['active'] = dict(fever=fever, bonus=bonus_question, question=question, number=state['count'], wrong=0, seen=[], cooldowns={},
                                   limit=limit, quota_period=state['period'], issued_at=now.timestamp())
            return render(state['active'])
        daily = state.get('answer_penalties' if room == RANKED_COOLDOWN_ROOM_ID else 'daily_answers', {})
        wins = daily.get('wins', {}).get(player, 0)
        rank = answer_rank(db, room, player)
        cap = quiz_finale.ceiling(db, fixed, player) if finale else None
        if finale and (not active or (cap is not None and quiz_finale.points(db, player) >= cap)):
            return None
        if not finale and answer_complete(rank, wins):
            return None  # Intentionally silent, including malformed/incorrect attempts.
        if not active:
            return '✔️ 진행 중인 문제가 없습니다.\n✔️ !퀴즈로 시작해 주세요.'
        q = active['question']
        if not answer or not normalize(answer):
            return '사용법: !정답 [함선명/별명]'
        if not player:
            return '참가자 정보를 확인할 수 없어 정답을 처리하지 못했습니다.'
        if len(answer) > 100:
            return '함선명 또는 등록된 별명을 100자 이내로 입력해 주세요.'
        timestamp = self.now().timestamp()
        cooldowns = active.setdefault('cooldowns', {})
        penalties = state.get('answer_penalties', {})
        bonus = 0 if fever else answer_penalty_step(rank) * wins
        seconds = 0 if fever else answer_cooldown(db, room, player, state.get('room_name', ''), bonus)
        wait = answer_wait(active, player, timestamp, bonus, seconds)
        if wait > 0:
            if room == RANKED_COOLDOWN_ROOM_ID:
                notices = active.setdefault('cooldown_notices', [])
                if player in notices:
                    return None
                notices.append(player)
            remaining = math.ceil(wait)
            if room == RANKED_COOLDOWN_ROOM_ID:
                if answer_penalty_step(rank):
                    return f'· {remaining}초 후 정답 제출이 가능합니다.\n· 점수 및 쿨타임 확인: !내점수'
                return f'· 정답 제출은 {seconds}초마다 가능합니다.\n· {remaining}초 후 다시 시도해 주세요.'
            return f'· 정답 제출은 {seconds}초마다 가능합니다.\n· {remaining}초 후 다시 시도해 주세요.'
        key = normalize(answer)
        families = self.catalog.answers.get(key, set())
        if len(families) > 1:
            return '여러 함선에 해당하는 이름입니다. 정확한 함선명으로 답해 주세요.'
        attempt = [player, key[:200]]
        if attempt in active['seen']:
            return '✔️ 이미 제출한 오답입니다.\n✔️ 오답 횟수는 늘어나지 않습니다.'
        cooldowns[player] = timestamp
        if q['family'] in families:
            db.execute('INSERT INTO scores VALUES (?,?,?,1) ON CONFLICT(room,player) DO UPDATE SET points=points+1,name=excluded.name', (room,player,name[:100]))
            points = db.execute('SELECT points FROM scores WHERE room=? AND player=?', (room,player)).fetchone()[0]
            if room == RANKED_COOLDOWN_ROOM_ID:
                penalties['wins'][player] = penalties['wins'].get(player, 0) + 1
                penalties['players'][player] = answer_penalty_step(answer_rank(db, room, player)) * penalties['wins'][player]
                state['answer_penalties'] = penalties
            else:
                wins = state['daily_answers']['wins']
                wins[player] = wins.get(player, 0) + 1
            state['active'] = None
            reply = f"🎉 {name[:100]}님 정답!\n정답: {q['name']}\n\n+1점 · 누적 {points}점"
            if finale:
                if cap is not None and points >= cap:
                    reply += '\n✔️ 현재 획득 가능한 점수에 도달했습니다.'
                return reply
            completed = answer_complete(answer_rank(db, room, player), daily['wins'].get(player, 0))
            if completed:
                reply += '\n✔️ 오늘 정답 5회 완료'
            if active.get('bonus'):
                return reply
            now = self.now()
            if state['count'] >= quota_limit(now):
                notice = ('퀴즈가 소진되었습니다.\n'
                          f'다음 퀴즈시간은 {next_quiz_hour(now)}시 입니다.\n\n'
                          + ranking_text(db, room))
                return QuizReply(reply, (notice,))
            return reply if completed else reply + '\n다음 문제: !퀴즈'
        active['seen'].append(attempt)
        active['wrong'] += 1
        if active['wrong'] in (3,5,7,10):
            return '• 틀렸습니다! 새 힌트를 공개합니다.\n\n' + render(active)
        return f"• 틀렸습니다! · 오답 {active['wrong']}회"


@lru_cache(maxsize=1)
def service():
    return QuizService(QuizCatalog(), ROOT/'.quiz/quiz.sqlite3')
