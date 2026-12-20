import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import requests
import kanlog_drops as drops

ROOT = Path(__file__).resolve().parents[1]


class KanlogTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))['maps']['5-5']

    def test_real_boss_and_rank_selection_without_network(self):
        for query, expected in [
            ('!드랍 5-5', '· 比叡 - S 12.65% / A 7.13%'),
            ('!드랍 5-5 S', '· 比叡 - S 12.65%'),
            ('!드랍 5-5 A', '· 比叡 - A 7.13%'),
        ]:
            with patch.object(requests, 'get', side_effect=AssertionError('Commands must be offline')):
                text = drops.format_reply(query, self.data, lambda i, n: n)
            self.assertIn(expected, text)
            self.assertNotIn('\n\n', text)
            self.assertNotIn('No Drop', text)
            self.assertNotIn('青葉', text)  # Common, non-limited.
            if query.endswith(' S'):
                self.assertNotIn(' / A ', text)
            if query.endswith(' A'):
                self.assertNotIn(' S ', text)
        text = drops.format_reply('!드랍 5-5', self.data, lambda i, n: n)
        self.assertIn('· Atlanta - S 1.10% / A 1.14% (한정)', text)

    def test_specific_node_rank_case_and_invalid_queries(self):
        text = drops.format_reply('!드랍 5-5-p s', self.data, lambda i, n: n)
        self.assertTrue(text.startswith('5-5-P Drop (S승)\n'))
        self.assertNotIn('Boss', text)
        self.assertNotIn(' / A ', text)
        for query in ('!드랍', '!드랍 8-5', '!드랍 5-5 B', '!드랍 5-5-P S extra'):
            self.assertEqual(drops.format_reply(query, self.data, str), drops.USAGE)
        self.assertIn('자료가 없습니다', drops.format_reply('!드랍 5-5-Z', self.data, str))

    def test_common_limited_included_and_unobserved_ranks_omitted(self):
        data = copy.deepcopy(self.data)
        data['rows'] = [dict(cell='19', ship_id=1, name='Test', rarity='common', limited=True,
                            ranks={'s': {'rate': 0.005, 'count': 1}, 'a': {'rate': 0, 'count': 0}})]
        self.assertEqual(drops.format_reply('!드랍 5-5', data, lambda i,n:n),
                         '5-5 Boss Drop (S/A)\n· Test - S <0.01% (한정)')
        self.assertIn('기록이 없습니다', drops.format_reply('!드랍 5-5 A', data, lambda i,n:n))

    def test_short_map_queries_and_ship_name_separation(self):
        for query in ('55p', '55P', '5-5-P', '5-5p', '55-P'):
            self.assertEqual(drops.parse_map_query(query), ('5-5', 'P', None))
            self.assertEqual(drops.format_reply('!드랍 '+query, self.data, lambda i,n:n),
                             drops.format_reply('!드랍 5-5-P', self.data, lambda i,n:n))
        self.assertTrue(drops.format_reply('!드랍 55', self.data, lambda i,n:n).startswith('5-5 Boss Drop (S/A)\n'))
        self.assertTrue(drops.format_reply('!드랍 55p s', self.data, lambda i,n:n).startswith('5-5-P Drop (S승)\n'))
        for name in ('이26', '이-26', '伊26', 'U-511', '로500', '뽀이', '2411', '55팬티'):
            self.assertIsNone(drops.parse_map_query(name), name)

    def test_ship_query_returns_top_locations(self):
        data = copy.deepcopy(self.data)
        data['cells']['19']['boss'] = True
        text = drops.format_reply(
            '!드랍 아사시오', data, lambda i, n: n,
            lambda keyword: {1},
        )
        self.assertTrue(text.startswith('아사시오 Drop Table\n'))
        self.assertRegex(text, r'· 5-5 [A-Z] - S ')
        self.assertNotIn('S/A', text)
        self.assertLessEqual(len(text.splitlines()), 26)

    def test_unknown_ship_query_is_distinct_from_map_usage(self):
        text = drops.format_reply(
            '!드랍 존재하지않는함선', self.data, str,
            lambda keyword: set(),
        )
        self.assertEqual(text, drops.USAGE)

    def test_ooi_ship_query_distinguishes_both_73_bosses_with_original_rates(self):
        bundle = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))
        snapshot = {'maps': {'7-3': bundle['maps']['7-3']}}
        original = copy.deepcopy(snapshot)
        with patch.object(requests, 'get', side_effect=AssertionError('Commands must be offline')):
            text = drops.format_reply('!드랍 오오이', snapshot, lambda i,n:n, lambda _: {24})
        self.assertIn('· 7-3-1 Boss - S 2.19%', text)
        self.assertIn('· 7-3-2 Boss - S 2.10% / A 1.57%', text)
        self.assertNotIn('· 7-3 Boss', text)
        self.assertEqual(snapshot, original)

    def test_ship_query_labels_all_multi_boss_maps_by_node_not_result_order(self):
        for map_name, labels in drops.BOSS_STAGES.items():
            cells = {str(i): {'label': label, 'boss': True} for i,label in enumerate(labels,1)}
            rows = [{'cell': str(i), 'ship_id': 24, 'limited': False,
                     'ranks': {'s': {'count': i, 'rate': float(i)}}} for i in reversed(range(1,len(labels)+1))]
            snapshot = {'maps': {map_name: {'cells': cells, 'rows': rows}}}
            text = drops.format_reply('!드랍 오오이', snapshot, lambda i,n:n, lambda _: {24})
            for stage in range(1,len(labels)+1):
                self.assertIn(f'· {map_name}-{stage} Boss - S {stage:.2f}%', text)
            self.assertNotIn(f'· {map_name} Boss', text)

    def test_single_boss_and_normal_nodes_keep_existing_ship_query_labels(self):
        snapshot = {'maps': {'2-3': {
            'cells': {'1': {'label': 'N', 'boss': True}, '2': {'label': 'E', 'boss': False}},
            'rows': [{'cell': str(i), 'ship_id': 24, 'limited': False,
                      'ranks': {'s': {'count': 1, 'rate': 1.0}}} for i in (1,2)]}}}
        text = drops.format_reply('!드랍 오오이', snapshot, lambda i,n:n, lambda _: {24})
        self.assertIn('· 2-3 Boss - S 1.00%', text)
        self.assertIn('· 2-3 E - S 1.00%', text)

    def test_unknown_multi_boss_node_is_shown_explicitly_without_guessing_stage(self):
        snapshot = {'maps': {'7-3': {'cells': {'1': {'label': 'X', 'boss': True}},
                    'rows': [{'cell': '1', 'ship_id': 24, 'limited': False,
                              'ranks': {'s': {'count': 1, 'rate': 1.0}}}]}}}
        text = drops.format_reply('!드랍 오오이', snapshot, lambda i,n:n, lambda _: {24})
        self.assertIn('· 7-3-X Boss - S 1.00%', text)
        self.assertNotIn('· 7-3-1 Boss', text)

    def test_parser_denominators_and_structural_failure(self):
        html = '''<button data-cell-no="19" data-cell-label="S">S(Boss)</button>
        集計: 2026/10/15 ～ 更新: 2026/10/19 23:00:27
        <tr class="js-drop-rate-row" data-row-key="19-1-0" data-map-lv="0"
          data-ship-id="1" data-ship-name="Test"
          data-m='["Test","common","type",0,0,0,0,0,0,0,1,0,0,1,0,0]'></tr>
        <script id="drop-rate-row-variant-data" type="application/json">
        {"19-1-0":{"s":{"r":100,"c":1}}}</script>
        <script id="drop-rate-rank-variant-total-data" type="application/json">
        {"0:s":{"19":1},"0:a":{"19":0}}</script>'''
        data = drops.parse_page(html)
        self.assertTrue(data['rows'][0]['limited'])
        self.assertEqual(data['period_start'], '2026/10/15')
        badge_html = html.replace('></tr>', '><span class="limited-badge-row">期間限定 '
                                  '<span>【秋刀魚祭り2026】</span></span></tr>')
        self.assertEqual(drops.parse_page(badge_html)['rows'][0]['limited_event'], '秋刀魚祭り2026')
        self.assertEqual(data['rows'][0]['limited_event'], '')
        dotted = drops.parse_page(html.replace('2026/10/15', '2026.10.15')
                                  .replace('2026/10/19', '2026.10.19'))
        self.assertEqual(dotted, data | {'html_sha256': dotted['html_sha256']})
        self.assertEqual(dotted['source_updated'], '2026/10/19 23:00:27')
        with self.assertRaises(ValueError):
            drops.parse_page(html.replace('2026/10/15', '2026.13.15'))
        with self.assertRaises(ValueError):
            drops.parse_page(html.replace('"r":100', '"r":20'))
        with self.assertRaises((ValueError, KeyError)):
            drops.parse_page('<html>maintenance</html>')

    def test_current_event_unique_limited_prefix_for_map_and_ship_queries(self):
        data = copy.deepcopy(self.data)
        cell = next(k for k,v in data['cells'].items() if v['boss'])
        def row(ship, **changes):
            return dict(cell=cell, ship_id=ship, name='Ship'+str(ship),
                        rarity='unique', limited=True, limited_event=drops.CURRENT_LIMITED_EVENT,
                        ranks={'s': {'rate': 1.0, 'count': 1}}) | changes
        data['rows'] = [row(1), row(2, limited_event="H'ween2026"),
                        row(3, rarity='rare'), row(4, limited=False), row(5, limited_event='')]
        text = drops.format_reply('!드랍 55', data, lambda i,n:n)
        self.assertIn('★ Ship1 - S 1.00% (한정)', text)
        for i in (2,3,4,5):
            self.assertIn('· Ship'+str(i)+' -', text)
        ship_text = drops.format_reply('!드랍 Ship1', data, lambda i,n:n, lambda _: {1})
        self.assertIn('★ 5-5 Boss - S 1.00% (한정)', ship_text)
        data['rows'][0].pop('limited_event')
        self.assertNotIn('★', drops.format_reply('!드랍 55', data, lambda i,n:n))

    def test_schedule_and_persistent_retry_cache(self):
        now = datetime(2026, 10, 20, 1, 15, tzinfo=drops.JST).timestamp()
        self.assertEqual(datetime.fromtimestamp(drops.next_refresh(now), drops.JST).hour, 3)
        with tempfile.TemporaryDirectory() as directory:
            store = drops.DropStore(directory)
            store.due = 0
            with patch.object(requests, 'get', side_effect=requests.Timeout), patch.object(drops.time, 'time', return_value=now), self.assertLogs(drops.LOG, level='ERROR'):
                store.refresh_if_due(now)
            self.assertEqual(store.snapshot['maps']['5-5'], self.data)
            restarted = drops.DropStore(directory)
            with patch.object(requests, 'get', side_effect=AssertionError('Must not immediately retry')):
                restarted.refresh_if_due(now + 60)
            self.assertGreater(restarted.due, now + 60)

    def test_successful_refresh_is_saved_and_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            store = drops.DropStore(directory)
            store.due = 0
            fresh = dict(store.snapshot['maps']['1-1'], source_updated='2099/10/20 01:00:00')
            with patch.object(requests, 'get') as get, patch.object(drops, 'parse_page', return_value=fresh):
                get.return_value.text = 'mock page'
                store.refresh_if_due()
                get.assert_called_once()
            self.assertEqual(drops.DropStore(directory).snapshot['maps']['1-1'], fresh)

    def test_full_seed_and_all_map_node_rank_commands(self):
        bundle = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))
        self.assertEqual(set(bundle['maps']), set(drops.MAPS))
        for name, snapshot in bundle['maps'].items():
            labels = [None] + [c['label'] for c in snapshot['cells'].values()]
            for label in labels:
                for rank in ('', ' S', ' A'):
                    query = name.replace('-', '') + (label or '') + rank
                    text = drops.format_reply('!드랍 ' + query, bundle, lambda i,n:n)
                    self.assertNotEqual(text, drops.USAGE, query)
                    self.assertNotIn('자료를 준비 중', text)
                    self.assertNotIn('\n\n', text)
                    self.assertLess(len(text), 4096)
            for row in snapshot['rows']:
                for rank, value in row['ranks'].items():
                    total = snapshot['totals']['0:' + rank][row['cell']]
                    self.assertAlmostEqual(value['rate'], value['count'] * 100 / total, delta=0.00011)

    def test_multi_boss_stages_and_no_boss(self):
        bundle = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))
        for name, labels in drops.BOSS_STAGES.items():
            final = drops.format_reply('!드랍 ' + name, bundle, lambda i,n:n).splitlines()[1:]
            explicit = drops.format_reply('!드랍 ' + name + '-' + labels[-1], bundle, lambda i,n:n).splitlines()[1:]
            self.assertEqual(final, explicit)
            for number, label in enumerate(labels, 1):
                stage = drops.format_reply(f'!드랍 {name}-{number}', bundle, lambda i,n:n)
                node = drops.format_reply(f'!드랍 {name}-{label}', bundle, lambda i,n:n)
                self.assertEqual(stage.splitlines()[1:], node.splitlines()[1:])
        self.assertEqual(drops.format_reply('!드랍 16', bundle, lambda i,n:n), '보스방이 존재하지 않습니다.')
        self.assertTrue(drops.format_reply('!드랍 16b', bundle, lambda i,n:n).startswith('1-6-B Drop (S/A)\n'))
        self.assertTrue(drops.format_reply('!드랍 56q2', bundle, lambda i,n:n).startswith('5-6-Q2 Drop (S/A)\n'))

    def test_refresh_spacing_resume_and_cycle_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            store = drops.DropStore(directory)
            store.due = 0
            fresh = store.snapshot['maps']['1-1']
            with patch.object(requests, 'get') as get, patch.object(drops, 'parse_page', return_value=fresh), patch.object(drops.time, 'time', return_value=1000):
                get.return_value.text = 'mock'
                store.refresh_if_due(1000)
                self.assertEqual(store.due, 1010)
                self.assertEqual(len(store.remaining), 37)
                get.assert_called_once()
                restarted = drops.DropStore(directory)
                self.assertEqual(restarted.remaining, store.remaining)
                restarted.refresh_if_due(1009)
                get.assert_called_once()
            restarted.remaining = ['1-1']
            restarted.due = 0
            with patch.object(requests, 'get'), patch.object(drops, 'parse_page', return_value=fresh):
                restarted.refresh_if_due()
            self.assertEqual(restarted.remaining, [])
            self.assertGreater(restarted.due, 0)

    def test_webhook_uses_original_room_and_no_get(self):
        import bot
        with patch.object(requests, 'get', side_effect=AssertionError('No network during command')), patch.object(requests, 'post') as post:
            post.return_value.status_code = 200
            response = bot.app.test_client().post('/webhook', json={'msg':'!드랍 5-5 S', 'json':{'chat_id':'123'}})
            self.assertEqual(response.status_code, 200)
            body = post.call_args.kwargs['json']
            self.assertEqual(body['room'], '123')
            self.assertIn('· 히에이 - S 12.65%', body['data'])
            self.assertNotIn(' / A ', body['data'])

    def test_rare_index_refresh_uses_one_request_and_persists(self):
        rare = json.loads((ROOT / 'data/kanlog_rare_seed.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            store = drops.DropStore(directory)
            store.remaining = [drops.RARE_TASK]
            store.due = 0
            with (patch.object(requests, 'get') as get,
                  patch.object(drops, 'parse_rare_page', return_value=rare)):
                get.return_value.text = 'mock'
                store.refresh_if_due()
            get.assert_called_once()
            self.assertEqual(get.call_args.args[0], drops.RARE_URL)
            self.assertEqual(store.remaining, [])
            restarted = drops.DropStore(directory)
            self.assertEqual(restarted.snapshot['rare'], rare)

    def test_rare_index_seed_has_only_badged_ships(self):
        rare = json.loads((ROOT / 'data/kanlog_rare_seed.json').read_text(encoding='utf-8'))
        self.assertEqual(len(rare['groups']), 8)
        self.assertEqual(sum(map(len, rare['groups'].values())), 77)
        self.assertIn('Javelin', rare['groups']['구축'])
        self.assertEqual(rare['groups']['경순'], ['朝日', '能代', '矢矧', '酒匂', '大淀', 'Atlanta'])
        self.assertNotIn('Phoenix', rare['groups']['경순'])

    def test_limited_drop_groups_use_rare_page_badges_only(self):
        import bot
        bundle = {'rare': json.loads((ROOT / 'data/kanlog_rare_seed.json').read_text(encoding='utf-8'))}
        with patch.object(requests, 'get', side_effect=AssertionError('No GET for commands')):
            reply = drops.format_limited_reply(bundle, bot.kanlog_ship_name)
        self.assertEqual([line for line in reply.splitlines() if line.startswith('[')],
                         [f'[{group}]' for group in drops.LIMITED_GROUPS])
        self.assertIn('[경순]\n아사히 / 노시로 / 야하기 / 사카와 / 오요도 / 애틀랜타', reply)
        self.assertIn('\n\n[경순]\n', reply)
        self.assertNotIn('피닉스', reply)
        self.assertLess(len(reply), 4000)

    def test_limited_list_stars_current_event_without_space_and_explains_it(self):
        bundle = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))
        bundle['rare'] = json.loads((ROOT / 'data/kanlog_rare_seed.json').read_text(encoding='utf-8'))
        with patch.object(requests, 'get', side_effect=AssertionError('No network during commands')):
            reply = drops.format_limited_reply(bundle, lambda i,n: {'Javelin':'제블린'}.get(n,n))
        self.assertTrue(reply.startswith('★ 최근 멘테에 추가된 한정 드랍\n\n'))
        self.assertIn('★Nevada', reply)
        self.assertNotIn('★제블린', reply)
        self.assertNotIn('★ Nevada', reply)
        self.assertNotIn('★伊201', reply)
        self.assertNotIn('★伊203', reply)
        self.assertNotIn('★伊36', reply)

    def test_roster_changes_expire_stars_but_maintenance_updates_do_not(self):
        bundle = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))
        bundle['rare'] = json.loads((ROOT / 'data/kanlog_rare_seed.json').read_text(encoding='utf-8'))
        cases = [r for m in bundle['maps'].values() for r in m['rows']
                 if drops.drop_prefix(r) == '★']
        ship_id = cases[0]['ship_id']
        map_name = next(name for name, m in bundle['maps'].items()
                        if any(r['ship_id'] == ship_id for r in m['rows']))
        cell = next(r['cell'] for r in bundle['maps'][map_name]['rows'] if r['ship_id'] == ship_id)
        label = bundle['maps'][map_name]['cells'][cell]['label']
        commands = [lambda: drops.format_limited_reply(bundle, lambda i,n:n),
                    lambda: drops.format_reply('!드랍 Test', bundle, lambda i,n:n, lambda _: {ship_id}),
                    lambda: drops.format_reply(f'!드랍 {map_name}-{label}', bundle, lambda i,n:n)]
        for updated in ('maintenance_posts.json', 'maintenance_summary.json'):
            with self.subTest(updated=updated), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for name in ('kanlog_current_event.json', 'kanlog_rare_seed.json', 'maintenance_posts.json', 'maintenance_summary.json'):
                    (root / name).write_text((ROOT / 'data' / name).read_text(encoding='utf-8'), encoding='utf-8')
                with patch.object(drops, 'DATA_DIR', root):
                    for command in commands:
                        self.assertIn('★', command())
                    item = json.loads((root / updated).read_text(encoding='utf-8'))
                    item['date'] = '2026-12-01'
                    (root / updated).write_text(json.dumps(item), encoding='utf-8')
                    for command in commands:
                        self.assertIn('★', command())
                    changed = copy.deepcopy(bundle)
                    changed['rare']['groups']['구축'].append('New limited ship')
                    bundle['rare'], original = changed['rare'], bundle['rare']
                    for command in commands:
                        self.assertNotIn('★', command())
                    self.assertIn('[구축]', commands[0]())
                    bundle['rare'] = original

    def test_roster_order_and_statistics_do_not_expire_but_removal_does(self):
        rare = json.loads((ROOT / 'data/kanlog_rare_seed.json').read_text(encoding='utf-8'))
        bundle = {'rare': copy.deepcopy(rare)}
        for values in bundle['rare']['groups'].values():
            values.reverse()
        bundle['rare']['source_updated'] = '2099/01/01 00:00:00'
        self.assertEqual(drops.active_limited_event(bundle), drops.CURRENT_LIMITED_EVENT)
        bundle['rare']['groups']['구축'].pop()
        self.assertEqual(drops.active_limited_event(bundle), '')

    def test_missing_roster_metadata_hides_stars(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(drops, 'DATA_DIR', Path(directory)):
            self.assertEqual(drops.active_limited_event(), '')
            row = dict(rarity='unique', limited=True, limited_event=drops.CURRENT_LIMITED_EVENT)
            self.assertEqual(drops.drop_prefix(row), '·')

    def test_ended_24_drops_excluded_from_both_lookup_directions(self):
        bundle = json.loads((ROOT / 'data/kanlog_maps_seed.json').read_text(encoding='utf-8'))
        reply = drops.format_reply('!드랍 2-4', bundle, lambda i, n: n)
        self.assertNotIn('Phoenix', reply)
        self.assertNotIn('Heywood', reply)
        for ship_id in (952, 941):
            reverse = drops.format_reply('!드랍 test', bundle, lambda i, n: n, lambda _: {ship_id})
            self.assertNotIn('2-4 Boss', reverse)

    def test_limited_drop_webhook_preserves_room_and_help(self):
        import bot
        self.assertIn('!한정드랍', bot.COMMANDS['!도움말'])
        self.assertNotIn('!기간한정', bot.COMMANDS['!도움말'])
        with (patch.object(requests, 'get', side_effect=AssertionError('No GET for commands')),
              patch.object(requests, 'post') as post):
            post.return_value.status_code = 200
            response = bot.app.test_client().post('/webhook', json={
                'msg': '!한정드랍', 'json': {'chat_id': '123'},
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(post.call_args.kwargs['json']['room'], '123')
        self.assertIn('[구축]\n', post.call_args.kwargs['json']['data'])
