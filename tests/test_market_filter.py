"""Allow-list, exclusions and strict per-unit CNY price regression tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from deskrawl.harvest_book import HarvestBook, row_for
from deskrawl.market_catalog import APPS, catalog
from deskrawl.market_quotes import Prices, Target, price_fen, target_for


def receipt(name, quality, kind='装备', game='tbh', **extra):
    return row_for(dict(name=name, quality=quality, kind=kind, count=3, **extra),
                   game, '2026-12-29T10:22:00', 'plague20', 'receipt', 0, '进包')


class MarketFilter(TestCase):
    def test_manifest_versions_have_exact_matches_or_explicit_exclusion(self):
        for game,count in [('deskrawl',300),('tbh',1142)]:
            book=catalog(game)
            self.assertEqual(len(book.hashes),count)
            for name,entries in book.by_name.items():
                for v in entries:
                    row=receipt(name,v.grade,v.group,game)
                    t=target_for(row)
                    if t.eligible:
                        self.assertEqual(t.app,APPS[game])
                        self.assertEqual(t.exact,v.market_hash)
                    elif row['excluded_from_stats']:
                        self.assertEqual((game,v.group),('tbh','雕刻材料'))
                    else:
                        self.assertEqual(t.reason,'版本待核', (name, v))

    def test_market_group_and_name_must_both_match(self):
        for name,grade,expected in [
                ('暴风之杖','传奇','Tempest Staff (Legendary) A'),
                ('古代箭','传奇','Ancient Arrow (Legendary) C'),
                ('次元斧','超凡','Dimensional Axe (Beyond) A'),
                ('青铜锭','罕见','Bronze Ingot'),
                ('黑曜石碎片','罕见','Obsidian Shard'),
                ('被污染的圣物','传奇','Contaminated Relic (Legendary)'),
                ('被污染的圣物','稀有','Contaminated Relic (Rare)'),
                ('骰子','不朽','Dice')]:
            with self.subTest(name=name,grade=grade):
                t=target_for(receipt(name,grade))
                self.assertTrue(t.eligible)
                self.assertEqual(t.exact,expected)
        for name,grade in [('暴风之杖','稀有'),('次元斧','罕见'),('青铜锭','传奇'),
                           ('被污染的圣物','待核'),('灵魂石碎片','传奇'),('空灵魂石-折磨','天界')]:
            self.assertFalse(target_for(receipt(name,grade)).eligible)
        for grade,market in [('神圣','Violet Skybow'),('远古神圣','Violet Skybow (Ancient)')]:
            self.assertEqual(target_for(receipt('紫霄之弓',grade,game='deskrawl')).exact,market)

    def test_engraving_is_not_decoration_or_socket(self):
        for name,grade,kind in [('银制臂甲','罕见','装备'),('月光石吊坠','稀有','装备'),
                                ('古树树液','稀有','材料'),('狼牙','罕见','待核'),
                                ('哥布林兽皮','普通','材料'),('蘑菇孢子','品质待核','待核'),
                                ('自定义材料','稀有级','雕刻材料')]:
            row=receipt(name,grade,kind)
            self.assertTrue(row['excluded_from_stats'],name)
            self.assertTrue(row['exclusion_reason'])
            self.assertFalse(target_for(row).eligible)
        for name,grade,kind in [('狼牙','传奇','材料'),('月光石吊坠','传奇','饰品'),
                                ('黄玉','稀有','材料'),('青铜锭','罕见','材料'),
                                ('灵魂石碎片','传奇','材料'),('骷髅','传奇','雕刻材料'),
                                ('永恒手套','稀有','装备'),('某雕刻槽武器','稀有','装备')]:
            self.assertFalse(receipt(name,grade,kind)['excluded_from_stats'])
        self.assertFalse(receipt('古树树液','普通','材料','deskrawl')['excluded_from_stats'])

    def test_no_requests_from_blocked_or_excluded_even_on_manual_refresh(self):
        with TemporaryDirectory() as tmp:
            book=HarvestBook(Path(tmp),online=True)
            p=book.prices
            targets=[target_for(receipt('次元手套','稀有')),
                     target_for(receipt('蘑菇孢子','稀有','材料')),
                     target_for(receipt('铁锭','罕见','材料',bound=True)),
                     target_for(receipt('青铜锭','罕见','材料',marketable=False)),
                     target_for(receipt('金条','传奇','材料',game='tbh')),
                     target_for(receipt('势不可挡护手','远古传奇',game='deskrawl')),
                     Target(3678970,'Not an item',exact='Not an item')]
            book.targets={str(i):target for i,target in enumerate(targets)}
            with patch.object(p,'_get') as get:
                for t in targets:
                    self.assertFalse(p.update([t]))
                    q=p.display(t)
                    self.assertFalse(q['eligible'])
                    self.assertEqual(q['state'],'excluded')
                    self.assertIsNone(q['url'])
                    with self.assertRaises(ValueError):p._lookup(t)
                self.assertFalse(book.refresh(list(book.targets))['ok'])
                self.assertFalse(p.pending)
                get.assert_not_called()

    def test_threshold_uses_fresh_unit_price_in_fen(self):
        self.assertEqual(price_fen('¥1,024.5'),102450)
        with TemporaryDirectory() as tmp:
            p=Prices(tmp)
            t=target_for(receipt('金条','传奇','材料','deskrawl',stacked=True))
            for price,failed,expect in [('¥0.2',False,False),('¥0.21',False,False),
                                         ('¥0.22',False,True),('¥0.22',True,False),
                                         ('¥23.00',False,True),(None,False,False)]:
                p.entries[t.key]=dict(price=price,hash=t.exact,state='priced' if price else 'unlisted',
                                      at=time.time()-86400,failed=failed)
                q=p.display(t)
                self.assertIs(q['above_threshold'],expect)
                if failed:self.assertIsNone(q['price_fen'])
            p.entries[t.key].update(price='¥0.23',failed=time.time(),state='priced')
            self.assertFalse(p.display(t)['above_threshold'])

    def test_verified_market_hash_is_only_request(self):
        with TemporaryDirectory() as tmp:
            p=Prices(tmp)
            target=target_for(receipt('古代箭','传奇'))
            with patch.object(p,'_get',return_value=json.dumps(dict(success=True,lowest_price='¥0.22'))) as get:
                price=p._lookup(target)
                self.assertEqual(price['price'],'¥0.22')
                get.assert_called_once()
                url=urlsplit(get.call_args.args[0])
                self.assertTrue(url.path.endswith('/priceoverview/'))
                self.assertEqual(parse_qs(url.query)['market_hash_name'],[target.exact])
