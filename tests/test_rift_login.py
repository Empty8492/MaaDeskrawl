"""Replay the panel and list changes without sending real game input."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import device, merchant, right_bag, rift_vision as rv, vision as vis
from deskrawl.rift_worker import DeskWorker
from deskrawl.town import roof


def canvas():
    return np.zeros((*vis.SHAPE, 3), np.uint8)


def put(im, x, y, pixels):
    h,w = pixels.shape[:2]
    im[y:y+h,x:x+w] = pixels


def spawn():
    im=canvas()
    put(im,715,815,rv.template('arrival-awning'))
    put(im,954,797,rv.template('arrival-smith'))
    put(im,1243,900,rv.template('arrival-chest'))
    im[980:1002,1540:1580]=(227,201,162)
    return im


class RiftLogin(unittest.TestCase):
    def test_panned_grocer_requires_snow_and_independent_vault_or_hover(self):
        import cv2
        frame=canvas()
        roof_image=vis.template('shop-roof')
        # Same roof at a different sampling phase, with high-frequency noise.
        noise=np.random.default_rng(22).normal(0,roof_image.std()*.83,roof_image.shape)
        sampled=np.clip(roof_image.astype(float)+noise,0,255).astype(np.uint8)
        put(frame,1062,755,sampled)
        score,_=vis.locate(frame,'shop-roof',(850,733,1390,839))
        self.assertTrue(.74<=score<.80,score)
        self.assertIsNone(roof(frame))
        put(frame,1063,902,vis.template('arrival-vault'))
        self.assertIsNone(roof(frame))
        frame[964:996,990:1221,0]=210
        self.assertEqual(roof(frame),(1093,922))
        frame[901:953,1050:1150]=0
        self.assertIsNone(roof(frame))
        # After leaving storage the hero can cover most of the vault.
        put(frame,1112,902,vis.template('arrival-vault')[:,-18:])
        self.assertIsNone(roof(frame))
        with patch.object(rv,'statue',return_value=(1864,811)):
            self.assertEqual(roof(frame),(1093,922))
            frame[901:953,1050:1150]=0
            self.assertIsNone(roof(frame))
        put(frame,1076,902,vis.template('arrival-vault'))
        self.assertIsNone(roof(frame))
        with patch('deskrawl.town.chest_hover',return_value=True):
            self.assertEqual(roof(frame),(1093,922))
            frame[755:811,1062:1182]=0
            self.assertIsNone(roof(frame))

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        p=patch('deskrawl.farm.DATA',root)
        p.start()
        self.addCleanup(p.stop)
        self.dev=Mock()
        self.worker=DeskWorker(self.dev,Mock(),folder=root/'state',ledger_dir=root)
        self.addCleanup(self.worker.close)

    def test_only_walk_from_known_unobstructed_pose(self):
        im=spawn()
        self.assertEqual(rv.arrival_walk(im),(1560,991))
        im[983:1000,1545:1565]=0
        self.assertIsNone(rv.arrival_walk(im))
        im=spawn()
        im[797:843,954:1077]=0
        self.assertIsNone(rv.arrival_walk(im))

    @patch('deskrawl.rift_worker.pause')
    def test_fresh_rift_launch_walks_once_without_selling(self, _):
        w=self.worker
        im=spawn()
        w.observe(im,'rift50')
        self.assertEqual(w.farm.session['stage'],'route_return')
        self.dev.click.side_effect=lambda xy,guard,sent: sent() if guard(im) else self.fail()
        w._return(im)
        w._return(im)
        self.dev.click.assert_called_once()
        self.dev.key.assert_not_called()
        arrived=canvas()
        put(arrived,923,777,vis.template("arrival-roof"))
        self.assertIsNone(roof(arrived))
        put(arrived,942,902,vis.template("arrival-vault"))
        arrived[969:997,875:1094,0]=220
        put(arrived,1699,765,rv.template("arrival-memorial"))
        self.assertEqual(rv.statue(arrived),(1750,799))
        w._return(arrived)
        self.assertEqual(w.farm.session['stage'],'map')
        w.farm.stash.do_map(arrived)
        self.assertEqual(w.farm.session['stage'],'rift_gate')
        w._gate(arrived)
        with self.assertRaisesRegex(device.Blocked,'未重复'):
            w._gate(arrived)
        self.dev.key.assert_called_once_with('I')

    def test_old_inventory_is_archived_only_for_clean_arrival(self):
        w=self.worker
        w.observe(canvas(),'rift50')
        f=w.farm
        old=f.session["id"]
        f.last_count=47
        f.session.update(new_slots={"8":"prior"},baseline=[0,1],used=47)
        w.observe(spawn(),'rift50')
        self.assertNotEqual(f.session["id"],old)
        self.assertTrue((w.folder/('login-'+old+'.json')).is_file())
        self.assertTrue(f.session['route_only'])
        self.assertNotIn('new_slots',f.session)
        self.assertIsNone(f.last_count)

    def test_no_rebase_or_walk_while_pending(self):
        w=self.worker
        w.observe(canvas(),'rift50')
        w.farm.session['pickup_intent']={'before':3}
        w.observe(spawn(),'rift50')
        self.assertEqual(w.farm.session['stage'],'hold')
        self.assertEqual(w.farm.session['pickup_intent'],{'before':3})
        self.dev.click.assert_not_called()

    def test_login_panel_readable_but_does_not_authorize_merchant(self):
        im=canvas()
        put(im,1554,322,vis.template("role"))
        self.assertFalse(rv.login_bag(im))
        put(im,1695,1009,vis.template("bagfoot"))
        im[748,1383]=200
        self.assertTrue(right_bag.present(im))
        normalized=right_bag.view_of(im)
        self.assertTrue(vis.role(normalized))
        self.assertEqual(normalized[767,499,0],200)
        self.assertFalse(merchant.shop(im))
        self.assertFalse(merchant.shifted_bag(im))

    def test_uncertain_row_requires_independent_neighbor_readings(self):
        im=canvas()
        for seq,expected in [
            ([('层级30',.999)],False),
            ([('层级50',.911),('49',.99),('50',.99),('51',.99)],True),
            ([('层级50',.911),('49',.99),('50',.99),('51',.92)],False),
        ]:
            with patch.object(rv,'line',side_effect=seq):
                self.assertEqual(rv.tier50_label(im,Mock(),(810,840)),expected)

    @patch('deskrawl.rift_worker.pause')
    def test_similar_thirty_scrolls_without_clicking(self, _):
        w=self.worker
        im=canvas()
        w.observe(im,'rift50')
        w.farm.session.update(stage='rift_gate',gate_balance=7033)
        entry=dict(row=(810,870),origin=(1,436),selected=False)
        with patch.object(rv,'entry',return_value=entry), \
             patch.object(rv,'line',return_value=('层级30',.999)), \
             patch.object(rv,'list_bounds',return_value=(22,31)):
            w._gate(im)
        self.dev.scroll.assert_called_once_with((818,723),-3)
        self.dev.click.assert_not_called()
        self.assertNotIn('navigation_intent',w.farm.session)
