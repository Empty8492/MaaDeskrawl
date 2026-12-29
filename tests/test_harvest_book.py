"""Local-only tests. No live input or Steam requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import sqlite3
import time

import numpy as np

from deskrawl import market_quotes as m, tbh_harvest as h
from deskrawl.harvest_book import HarvestBook, row_for, _proof, _tbh_rows
from deskrawl.loot_icons import _matching_slots
from deskrawl.tbh_worker import TBHWorker


class Quotes(TestCase):
    def test_market_match_never_crosses_grade_or_variant(self):
        target=m.target_for(dict(game='tbh',name='次元铠甲',quality='超凡'))
        a='Dimensional Armor (Beyond) A'
        c='Dimensional Armor (Beyond) C'
        self.assertEqual(m.choose_hash(target,[a,'Dimensional Armor (Legendary) A']),a)
        self.assertIsNone(m.choose_hash(target,[a,c]))
        self.assertIsNone(m.choose_hash(target,['Other (Beyond) A','Dimensional Armor (Immortal) A']))
        self.assertFalse(m.target_for(dict(game='tbh',name='次元铠甲',quality='待核')).eligible)
        known=m.target_for(dict(game='tbh',name='次元铠甲',quality='超凡',market_variant='C'))
        self.assertEqual(m.choose_hash(known,[c,a]),c)
        self.assertIsNone(m.choose_hash(known,[a]))

    def test_no_black_mist_price_for_ancient(self):
        desk=dict(game='deskrawl',name='势不可挡护手')
        with patch.object(m,'desk_index',return_value={'势不可挡护手':{('black','Gloves (Black Mist)')}}):
            for grade in ['远古传奇','普通传奇','橙色','品质待核']:
                self.assertFalse(m.target_for(dict(**desk,quality=grade)).eligible)
            self.assertEqual(m.target_for(dict(**desk,quality='黑雾传奇')).exact,'Gloves (Black Mist)')
        self.assertIn('4623570/Gold%20Bar',m.target_for(dict(game='deskrawl',name='金条')).link())

    def test_localized_search_proof(self):
        app=3678970
        name='Eternal Bow (Immortal) C'
        def page(n):
            result=dict(strHash=name,asset_description=dict(appid=app,market_hash_name=name))
            data=dict(start=0,eResult=1,total_count=n,results=[result])
            query=dict(queryKey=['market_search',dict(appid=app,strQuery='Eternal Bow')],
                       state=dict(data=dict(pages=[data])))
            script=json.dumps(dict(renderContext=dict(queryData=json.dumps(dict(queries=[query])))))
            return ('<script id="valve-ssr-data">'+script+'</script>').encode()
        self.assertEqual(m.parse_search(page(1),app,'Eternal Bow'),[name])
        with self.assertRaises(ValueError):m.parse_search(page(2),app,'Eternal Bow')
        with self.assertRaises(ValueError):m.parse_search(page(1),4623570,'Eternal Bow')

    def test_cny_lowest_only(self):
        self.assertEqual(m.price_cny('{"success":true,"lowest_price":"¥ 1,035.08","median_price":"¥4"}'),'¥1,035.08')
        self.assertIsNone(m.price_cny('{"success":true}'))
        for invalid in ['{"success":false}','{"success":true,"lowest_price":"$2.00"}']:
            with self.assertRaises(ValueError):m.price_cny(invalid)

    def test_session_prices_are_fixed_and_only_query_steam(self):
        with TemporaryDirectory() as tmp:
            p=m.Prices(tmp)
            t=m.target_for(dict(game='deskrawl',name='开光石'))
            p._get=Mock(return_value='{"success":true,"lowest_price":"¥ 1.60"}')
            self.assertFalse(p.update([t]))
            self.assertEqual(p.display(t)['state'],'unknown')
            p._get.assert_not_called()
            p.entries[t.key]=p._lookup(t)
            url=p._get.call_args.args[0]
            self.assertTrue(url.startswith(m.STEAM+'priceoverview/'))
            self.assertIn('currency=23',url)
            self.assertIn('country=CN',url)
            p.online=True
            p.completed.add(t.key)
            self.assertEqual(p.display(t)['state'],'priced')
            p.entries[t.key]['at']-=86400
            self.assertEqual(p.display(t)['state'],'priced')
            p.entries[t.key]['failed']=time.time()
            self.assertEqual(p.display(t)['state'],'stale')
            self.assertEqual(p.display(t)['price'],'¥1.60')
            p.cooldown=time.monotonic()+33
            self.assertFalse(p.update([t]))


class Receipts(TestCase):
    def test_stack_icons_do_not_shift_new_items(self):
        rows=[dict(slot=3,stacked=True,name='宝石'),dict(slot=11,stacked=False,name='护手')]
        self.assertEqual(list(_matching_slots(rows,[10])),[('宝石',2),('护手',10)])
        self.assertEqual(list(_matching_slots(rows,[2])),[])
        self.assertEqual(list(_matching_slots([dict(slot=0,stacked=True,name='错项')],[])),[])

    def test_ambiguous_color_or_quantity_stays_pending(self):
        raw=dict(id='d',name='唤风者之靴',quality='橙色',kind='装备',count=1)
        row=row_for(raw,'deskrawl','now','rift50','d',0,'进包')
        self.assertEqual((row['quality'],row['verified'],row['color']),('品质待核',False,'橙色'))
        raw.update(quality='新增占格',count=3)
        self.assertIsNone(row_for(raw,'deskrawl','now','rift50','d',0,'进包')['count'])

    def test_two_games_independent_and_outbox_duplicate_once(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'v2/tbh/evidence').mkdir(parents=True)
            item=dict(slot=11,stacked=True,name='灵魂石碎片',kind='材料',quality='传奇',count=2)
            evt=dict(game='tbh',kind='开箱',mode='plague20',when='2026-12-20T10:55:00',
                     loot_key='one',loot_items=[item],evidence='evidence/slot.png')
            with sqlite3.connect(root/'v2/events.sqlite3') as db:
                db.execute('CREATE TABLE events(id INTEGER PRIMARY KEY,payload TEXT)')
                for row in [evt,evt,dict(evt,kind='获得',loot_key='toast')]:
                    db.execute('INSERT INTO events(payload) VALUES (?)',(json.dumps(row),))
            db.close()
            proof=root/'v2/tbh/evidence/slot.png'
            proof.write_bytes(b'\x89PNG\r\n\x1a\n')
            self.assertIsNone(_proof(root/'v2','../v2/tbh/evidence/slot.png'))
            self.assertIsNone(_proof(root/'v2',str(proof.resolve())))
            desk=dict(id='d',batch='one',name='宝石',when='2026-12-20T10:54:00',quality='普通',
                      count=3,stacked=True,kind='材料')
            book=HarvestBook(root)
            a,b=book.snapshot(dict(items=[desk],warnings=[]))
            self.assertEqual((a['game'],a['count'],b['game'],b['count']),('tbh',2,'deskrawl',3))
            self.assertTrue(a['stacked'] and b['stacked'])
            self.assertTrue(book.evidence(a['id'])['ok'])
            self.assertFalse(book.evidence(str(proof))['ok'])

    def test_delayed_review_can_never_create_a_second_gain(self):
        row=dict(name='名称待核',quality='待核',slot=17,icon='original',verified=False,count=1)
        evt=dict(game='tbh',kind='进包',when='now',loot_key='k',loot_items=[row])
        card=dict(icon='original',slot=17,name='永恒护甲',quality='不朽',kind='装备',count=22)
        rev=dict(game='tbh',kind='进包复核',review_key='k',card=card)
        rows=list(_tbh_rows([(3,rev),(2,rev),(1,evt)],{}))
        self.assertEqual(len(rows),1)
        result=rows[0][0]
        self.assertEqual((result['name'],result['quality'],result['count']),('永恒护甲','不朽',1))
        card['icon']='other'
        self.assertFalse(next(_tbh_rows([(2,rev),(1,evt)],{}))[0]['verified'])

    def test_tbh_recheck_rejects_changed_slot(self):
        with TemporaryDirectory() as tmp:
            w=TBHWorker(Mock(),Mock(),Path(tmp)/'tbh')
            cells=(True,)+(False,)*103
            tiles=[np.zeros((45,45,3),np.uint8) for _ in cells]
            path=h.save_snapshot(w,cells,tiles)
            task=dict(key='test',after=path,items=[dict(slot=1,name='名称待核',quality='待核')])
            w.persist(review_cards=[task],harvest_session=w.harvest_session)
            tiles[0][:]=23
            with patch.object(h,'inspect_rows') as inspect:
                h.review_unchanged(w,(cells,tiles))
            inspect.assert_not_called()
            w.emit.assert_not_called()
