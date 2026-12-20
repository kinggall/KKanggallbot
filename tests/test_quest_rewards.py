"""Equipment rewards must not match requirements or unrelated item IDs."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

import quests

ROOT = Path(__file__).resolve().parents[1]


class RewardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = quests.QuestCatalog(ROOT)

    def test_alias_choices_quantity_and_stars(self):
        reply = self.catalog.reward_reply('3식 소나')
        self.assertEqual(reply, self.catalog.reward_reply('#47'))
        for value in ('B36 |', '확정 보상: 1개', 'By6 |', '선택 보상: 2개', '★2', '획득가능 갯수 : 총 8개'):
            self.assertIn(value, reply)

    def test_only_equipment_rewards_and_preserve_distinct_choice_groups(self):
        row = deepcopy(next(iter(self.catalog.items.values())))
        row.update(wiki_id='TEST1', unavailable=True)
        row['requirements'] = {'equipment': [{'id': 47}]}
        row['rewards']['other'] = [
            {'category': 'inventory', 'id': 47, 'amount': 99},
            {'category': 'equipment', 'id': 47, 'amount': 2},
            {'choices': [{'category': 'equipment', 'id': 47, 'amount': 1, 'stars': 4}]},
            {'choices': [{'category': 'equipment', 'id': 47, 'amount': 3}]},
        ]
        with patch.object(self.catalog, 'items', {'test': row}):
            reply = self.catalog.reward_reply('#47')
            self.assertIn('확정 보상: 2개', reply)
            self.assertIn('선택 보상: 1개 · ★4', reply)
            self.assertIn('선택 보상: 3개', reply)
            self.assertNotIn('(택1)', reply)
            self.assertNotIn('선택 보상 1:', reply)
            self.assertNotIn('선택 보상 2:', reply)
            self.assertIn('/종료)', reply)
            self.assertNotIn('99개', reply)
            row['rewards']['other'] = []
            self.assertIn('등록된 임무 보상에서 찾지 못했습니다', self.catalog.reward_reply('#47'))

    def test_total_counts_quantities_and_one_option_per_group(self):
        row = deepcopy(next(iter(self.catalog.items.values())))
        row.update(wiki_id='TEST1', frequency='monthly', unavailable=False)
        row['rewards']['other'] = [
            {'category': 'equipment', 'id': 47, 'amount': 2},
            {'choices': [{'category': 'equipment', 'id': 47, 'amount': 1},
                         {'category': 'equipment', 'id': 47, 'amount': 3}]},
            {'choices': [{'category': 'equipment', 'id': 47, 'amount': 4}]},
        ]
        ended = deepcopy(row)
        ended.update(wiki_id='OLD1', unavailable=True)
        with patch.object(self.catalog, 'items', {'test': row, 'old': ended}):
            reply = self.catalog.reward_reply('#47')
            self.assertIn('획득가능 갯수 : 총 9개', reply)
            self.assertIn('반복 임무는 각 1회 보상 기준', reply)
            self.assertIn('OLD1 |', reply)

    def test_six_tube_torpedo_requested_header(self):
        reply = self.catalog.reward_reply('시제 61cm 육연장(산소)어뢰')
        self.assertTrue(reply.startswith('[장비 보상 임무 · 시제 61cm 육연장(산소)어뢰]\n획득가능 갯수 : 총 2개\n'))

    def test_f144_named_equipment_rewards_are_searchable_without_saury_code_collision(self):
        reply = self.catalog.reward_reply('5연장 산소어뢰')
        self.assertIn('F144 |', reply)
        self.assertIn('확정 보상: 2개 · ★10', reply)
        self.assertIn('획득가능 갯수 : 총 3개', reply)
        self.assertNotIn('2611 F1 |', reply)
        self.assertIn('꽁치', self.catalog.reply('2611f1'))
        self.assertIn('오연장(산소)어뢰 ★10 x2', self.catalog.reply('F144'))

    def test_headquarters_personnel_inventory_reward_lookup(self):
        reply = self.catalog.reward_reply('사령부요원')
        self.assertIn('[아이템 보상 임무 · 사령부요원]', reply)
        self.assertIn('D18 |', reply)
        self.assertIn('확정 보상: 1개', reply)
        self.assertEqual(reply, self.catalog.reward_reply('사령부 요원'))

    def test_special_item_aliases_and_excluded_common_materials(self):
        for query, canonical in (('캐터펄트','시제갑판 캐터펄트'),
                                 ('카타펄트','시제갑판 캐터펄트'), ('상보','전투상보'),
                                 ('공창자원','공창자원')):
            reply = self.catalog.reward_reply(query)
            self.assertEqual(reply, self.catalog.reward_reply(canonical))
            self.assertIn('[아이템 보상 임무 ·', reply)
            self.assertIn('상세 조회:', reply)
        for query in ('훈장','포공자재','항공자재','신형포공병장자재','신형항공병장자재'):
            self.assertIn('검색에서 제외', self.catalog.reward_reply(query))

    def test_usage_unknown_and_ambiguous_names(self):
        self.assertEqual(self.catalog.reward_reply(' '), '사용법: !보상 장비명/아이템명')
        self.assertIn('장비를 찾지 못했습니다', self.catalog.reward_reply('없는장비xyz'))
        reply = self.catalog.reward_reply('소나')
        self.assertIn('장비를 선택해 주세요', reply)
        self.assertIn('!보상 #', reply)

    def test_actual_webhook_and_help(self):
        import bot
        with patch.object(quests, 'catalog', return_value=self.catalog), patch.object(bot.requests, 'post') as post:
            response = bot.app.test_client().post('/webhook', json={
                'msg': '!보상 3식 소나', 'json': {'chat_id': 'reward-test'}})
            self.assertEqual(response.status_code, 200)
            post.assert_called_once()
            self.assertEqual(post.call_args.kwargs['json']['data'], self.catalog.reward_reply('3식 소나'))
        self.assertIn('!보상 [장비명]', bot.COMMANDS['!도움말'])
