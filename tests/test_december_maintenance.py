import csv
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, patch

import quests
import guide_lookup
import maintenance_review
from development import DevelopmentCatalog
from equipment_lookup import EquipmentCatalog
from improvement import ImprovementCatalog
from initial_equipment import InitialEquipmentCatalog

ROOT=Path(__file__).resolve().parents[1]

class DecemberTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ROOT/'ships.csv').open(encoding='cp932',newline='') as f:
            cls.ships={int(r['艦船ID']):r for r in csv.DictReader(f)}
        cls.catalog=quests.QuestCatalog(ROOT)

    def test_all_five_forward_edges_stats_costs_and_required_stars(self):
        routes=json.loads((ROOT/'data/ship_remodel_supplement.json').read_text())['routes']
        for parent,target,level,stats in ((399,754,84,(11,89,0,20)),(354,755,74,(68,83,53,51)),
                                         (355,756,74,(62,86,56,52)),(246,757,57,(55,81,62,50)),
                                         (322,980,88,(66,90,78,51))):
            with self.subTest(target=target):
                a,b=self.ships[parent],self.ships[target]
                self.assertEqual(a['改装後'],b['艦名'])
                self.assertEqual(int(a['改装Lv']),level)
                self.assertEqual(tuple(int(b[k]) for k in ('火力最大','雷装最大','対空最大','装甲最大')),stats)
                self.assertEqual(routes[str(parent)]['target_id'],target)
        self.assertEqual(routes['399']['materials'][6:8],[20,20])
        self.assertEqual(routes['399']['materials'][11],2)
        self.assertEqual([(e['equipment_id'],e['count'],e['stars_min']) for e in routes['399']['equipment']],[(210,2,0),(522,1,4)])
        self.assertEqual([(e['count'],e['stars_min']) for e in routes['354']['equipment']],[(1,4),(2,4)])
        initial=InitialEquipmentCatalog(ROOT)
        self.assertEqual(initial.starting_items(self.ships[980]),[(266,7),(15,7),(27,7)])
        for sid in (754,755,756,757):self.assertEqual(initial.starting_items(self.ships[sid]),[])

    def test_improvement_cap_and_pending_official_helpers_are_not_fabricated(self):
        c=ImprovementCatalog(ROOT)
        text=c.describe(214,{}, {})
        self.assertIn('개수 상한: ★4',text)
        self.assertIn('★0~3 -',text)
        self.assertNotIn('★6~9 -',text)
        forms={754:('이58','개초',2)}
        text=c.describe_ship([754],'이58',forms)
        self.assertIn('★4까지',text)
        self.assertIn('공식 추가 확인 / 요일·상세 조건 확인 중',text)

    def test_development_new_availability_does_not_claim_old_rates_or_impossibility(self):
        c=DevelopmentCatalog(ROOT);e=EquipmentCatalog(ROOT)
        for item in (522,457,210,440,442,511):
            reply=c.reply('#'+str(item),e)
            self.assertIn('최신 수치 확인 중',reply)
            self.assertNotIn('개발불가',reply)
            self.assertNotIn('[최적]',reply)
        self.assertIn('최신 확률표는 확인 중',c.recipe_reply('#754 20/20/10/60',e,{},{}))

    def test_six_current_quests_rewards_expired_saury_and_permanent_torpedo(self):
        for code in ('2612B1','2612B2','2612B3','2612B4','B219','Cs2'):
            text=self.catalog.reply(code)
            self.assertIn('[보상]',text)
            self.assertNotIn('종료)',text)
        self.assertIn('3식 수중청음기 ★9 x2',self.catalog.reply('2612B3'))
        self.assertIn('격납고 증설 x4',self.catalog.reply('2612B4'))
        self.assertIn('종료)',self.catalog.reply('2611B1'))
        self.assertNotIn('종료)',self.catalog.reply('F144'))
        self.assertIn('2612 B4 |',self.catalog.reward_reply('전투상보'))
        # A downloaded, identity-checked cache must supply fleet images, not
        # the former text-only December shortcut. Keep the fixture offline.
        from scripts.collect_zekamashi import write_json
        for code in ('2612B1','2612B2','2612B3','2612B4','B219'):
            quest=self.catalog.items[self.catalog.by_code[code.casefold()]]
            with tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp)/quest['wiki_id'].replace(' ','_')
                folder.mkdir()
                image=folder/'fleet.jpg';image.write_bytes(b'local fixture')
                area=guide_lookup.sortie_maps(quest['requirements'])[0]
                url='https://zekamashi.net/kancolle-kouryaku/reviewed/'
                picture='https://zekamashi.net/wp-content/uploads/fleet.jpg'
                html=(f"<h1>{quest['name_jp']}</h1><div class='entry-content'>"
                      f"<h2>編成例</h2><h3>{area}</h3><p><img src='{picture}'></p>"
                      "<p>軽空1駆逐4【AE】</p><h2>まとめ</h2></div>")
                (folder/'article.html').write_text(html,encoding='utf-8')
                write_json(folder/'manifest.json',{'schema_version':2,'code':quest['wiki_id'],
                    'name_jp':quest['name_jp'],'url':url,'status':'downloaded',
                    'images':[{'url':picture,'file':'fleet.jpg'}]})
                text,images=guide_lookup.build_preview(code+' '+area,cache_root=Path(tmp))
                self.assertEqual(images,[image.resolve()])
                self.assertNotIn('출처:',text)
                self.assertNotIn('https://',text)

    def test_review_scheduler_waits_and_preserves_runtime_files(self):
        config=json.loads((ROOT/'data/maintenance_review_schedule.json').read_text())
        due=datetime.fromisoformat(config['run_after'])
        with tempfile.TemporaryDirectory() as tmp:
            send=Mock()
            maintenance_review.tick(due-timedelta(seconds=1),directory=Path(tmp),get=send)
            send.assert_not_called()
            with patch.object(maintenance_review,'inspect_sources',return_value=({'helpers':[],'development_changed':False},{'improvement':[],'development':[]})) as inspect:
                maintenance_review.tick(due,directory=Path(tmp))
                maintenance_review.tick(due,directory=Path(tmp))
                self.assertEqual(inspect.call_count,1)
                self.assertTrue((Path(tmp)/(config['id']+'-report.json')).exists())
