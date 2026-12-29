"""All input calls are mocked. No interaction with a live client."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock,patch
import cv2
import numpy as np

from deskrawl import bulk_sale as bulk
from deskrawl import control
from deskrawl.device import DATA,Blocked
from deskrawl.itemcheck import Card
from deskrawl.lootreader import LootReader
from deskrawl.merchant import grid,normalized,plan_storage,single_legendary


def image(path):
    if not path.is_file():raise unittest.SkipTest('缺本机回放样本')
    return cv2.imdecode(np.fromfile(path,np.uint8),1)


class BulkTests(unittest.TestCase):
    def test_filters_require_equipment_and_exact_three_rarities(self):
        f=image(DATA/'probe'/'shopMain.png')
        self.assertEqual(bulk.selections(f),(True,False,True,True,True))
        self.assertTrue(bulk.ready(f))
        for x,y in ((779,977),(918,978),(918,993),(918,1008)):
            wrong=f.copy()
            wrong[y-6:y+7,x-6:x+7]=f[986:999,773:786]
            self.assertFalse(bulk.ready(wrong))
        wrong=f.copy()
        wrong[986:999,773:786]=f[971:984,773:786]
        self.assertFalse(bulk.ready(wrong))
        self.assertFalse(bulk.ready(image(DATA/'probe'/'bank1.png')))

    def test_original_slots_need_lock_and_potion_proof(self):
        f=image(DATA/'probe'/'shopMain.png')
        session=dict(protected_baseline=list(range(5)))
        self.assertTrue(bulk.eligible_baseline(session,f,list(range(13))))
        self.assertFalse(bulk.eligible_baseline({},f,list(range(13))))
        self.assertFalse(bulk.eligible_baseline(dict(protected_baseline=list(range(6))),f,list(range(13))))
        for i in range(4):
            altered=f.copy()
            x,y=bulk.point(i)
            altered[y-60:y-42,x+744:x+757]=0
            self.assertFalse(bulk.eligible_baseline(session,altered,list(range(13))))

    def test_sale_pipeline_commits_intent_once_and_receipt_only_after_verification(self):
        # Two older individual transactions provide real before/after pictures
        # of two low-tier items. Replay only the visual delta as one transaction.
        key='1adbecf30fa647669b8da345ff117e4f'
        pre=image(DATA/'probe'/'shopMain.png')
        after=image(DATA/'trips'/key/(key+'-op-3-result.png'))
        app=Mock()
        app.reader=LootReader()
        app.session=dict(id='test',protected_baseline=list(range(5)),new_slots={'10':'a','12':'b'})
        app.last_count=13
        app.db.event.return_value=True
        app.dev.point.return_value=SimpleNamespace(x=0,y=0)
        def click(xy,guard,commit):
            self.assertEqual(xy,bulk.SELL)
            self.assertTrue(guard(pre))
            commit()
            self.assertEqual(app.session['pending_item']['operation'],'一键出售')
        app.dev.click.side_effect=click
        with TemporaryDirectory() as temp,patch.object(bulk,'pause'),patch.object(bulk,'DATA',Path(temp)), \
             patch('deskrawl.merchant.SALE',Path(temp)),patch('deskrawl.device.USER') as user, \
             patch('deskrawl.merchant.park',side_effect=[pre,after,after]):
            user.GetCursorPos.return_value=True
            bulk.run(app)
            bulk.run(app)
            self.assertEqual(app.dev.click.call_count,1)
            self.assertEqual(app.last_count,11)
            receipt=json.loads((Path(temp)/'transactions.jsonl').read_text(encoding='utf8'))
            self.assertEqual((receipt['slots'],receipt['gold'],receipt['count']),([11,13],689,2))
            self.assertEqual(receipt['source_keys'],{'11':'a','13':'b'})
            self.assertNotIn('pending_item',app.session)

    def test_wrong_filter_or_pending_trade_cannot_click(self):
        f=image(DATA/'probe'/'shopMain.png')
        f[986:999,773:786]=f[971:984,773:786]
        for s in (dict(id='x'),dict(pending_item={'key':'older'})):
            app=Mock(session=s)
            with patch('deskrawl.merchant.park',return_value=f),self.assertRaises(Blocked):
                bulk.run(app)
            app.dev.click.assert_not_called()

    def test_merchant_rejects_role_legendary_for_stash_even_after_a_failed_sale(self):
        cards=[Card('旧物','其他'),Card('红木猎弓','优秀武器','保留','商店悬停失败','装备'),
               Card('收割者护肩','传奇护肩','可出售','已核对','装备',397),
               Card('焰鞭魔之缰','稀有缰绳','保留','材料','使用'),
               Card('幻影形态符文','稀有符文','保留','材料','装备'),
               Card('黄金可汗之鞍','传奇仆从装备','保留','传奇仆从装备','装备'),
               Card('涌动心智吊坠','远古传奇项链','保留','远古传奇装备','装备')]
        session={'new_slots':{str(i):f'source-{i}' for i in range(len(cards))}}
        rows={i:c.row(i) for i,c in enumerate(cards)}
        self.assertEqual(set(plan_storage(session,rows)),{'5','6'})
        self.assertTrue(all(rows[i]['blocker'] for i in range(5)))
        self.assertTrue(single_legendary(cards[2],'装备'))
        self.assertFalse(single_legendary(cards[5],'装备'))

    def test_previous_bulk_deposit_is_archived_only_on_explicit_new_start(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            key='a'*32
            directory=root/'trips'/key
            directory.mkdir(parents=True)
            data=dict(id=key,stage='deposit',checking_pages=True,pre={'bag':31})
            f=root/'session.json'
            f.write_text(json.dumps(data))
            self.assertFalse(control.archive_legacy_deposit(root))
            (directory/'store-1-after.png').touch()
            self.assertTrue(control.archive_legacy_deposit(root))
            self.assertEqual(json.loads((directory/'manual-takeover.json').read_text()),data)
            self.assertFalse(control.archive_legacy_deposit(root))

    def test_legacy_paused_farm_is_never_resumed(self):
        with TemporaryDirectory() as temp,patch.object(control,'RUNTIME',Path(temp)),patch.object(control,'active',return_value=True):
            root=Path(temp)
            (root/'PAUSE').touch()
            (root/'status.json').write_text('{"stage":"deposit"}')
            self.assertIn('旧版',control.resume())
            self.assertTrue((root/'PAUSE').exists())
