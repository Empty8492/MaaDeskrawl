"""Offline replay of ambiguous name recognition and interrupted registration."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

from deskrawl.throne_ledger import Ledger, snapshot
from deskrawl.throne_panels import _pet_name


class HatchNameTests(TestCase):
    def read(self, scores):
        reader = Mock()
        reader._ocr.return_value = scores
        image = np.zeros((660, 790, 3), dtype=np.uint8)
        for i in range(4):
            image[104:124, 359+20*i:376+20*i] = 230
        return _pet_name(image, reader)

    def test_subthreshold_crop_needs_both_independent_checks(self):
        name = "测试精灵"
        self.assertEqual(self.read([(name,.916), (name,.945), (name,.941)]),name)
        self.assertEqual(self.read([(name,.916), (name,.945), (name,.939)]),"")
        self.assertEqual(self.read([(name,.916), ("测精灵",.992), (name,.96)]),"")
        self.assertEqual(self.read([("测精灵",.992)]*3),"")
        self.assertEqual(self.read([(name,.99), ("测试勇者",.98), (name,.99)]),"")

    def test_no_name_line_is_not_a_result(self):
        reader = Mock()
        self.assertEqual(_pet_name(np.zeros((660,790,3),dtype=np.uint8), reader),"")
        reader._ocr.assert_not_called()


class HatchReceiptTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pet = dict(pet="测试精灵",quality="史诗",new=True)
        self.ready = dict(nests=["可破壳","空窝","空窝"], waiting=0)
        self.empty = dict(nests=["空窝"]*3,waiting=0)
        self.book = self.open("sample")
        self.id = self.book.begin_action("破壳",self.ready,"1")

    def open(self, session):
        book=Ledger(self.root,session)
        self.addCleanup(book.close)
        return book

    def test_only_original_session_nest_and_id_can_reserve(self):
        self.assertFalse(self.book.reserve_registration("old",1,self.pet))
        self.assertFalse(self.open("other").reserve_registration(self.id,1,self.pet))
        self.assertFalse(self.book.reserve_registration(self.id,2,self.pet))
        self.assertFalse(self.book.reserve_registration(self.id,1,dict(self.pet,pet="")))
        self.assertIsNone(self.book.confirm_registration(self.id,self.empty))
        self.assertFalse(snapshot(self.root)["loot"])

    def test_interrupted_registration_survives_restart_and_cannot_be_repeated(self):
        self.book.note_action(self.id,"旧版本未核实")
        self.assertTrue(self.book.reserve_registration(self.id,1,self.pet))
        self.book.note_action(self.id,"失去前台")
        second = self.open("sample")
        self.assertEqual(second.pending_action()["after"]["phase"],"register_started")
        self.assertFalse(second.reserve_registration(self.id,1,self.pet))
        self.assertFalse(second.begin_action("破壳",self.ready,"1"))
        for wrong in (self.ready, {"nests":["空窝","待核","空窝"]}, {"nests":[]}):
            self.assertIsNone(second.confirm_registration(self.id, wrong))
        self.assertEqual(snapshot(self.root)["loot"],[])
        done=second.confirm_registration(self.id,self.empty)
        self.assertEqual(done["id"],self.id)
        self.assertEqual(done["outcome"],"confirmed")
        self.assertEqual(done["after"]["nest"],1)
        self.assertIsNone(self.book.confirm_registration(self.id,self.empty))
        self.assertFalse(self.book.reserve_registration(self.id,1,self.pet))
        state=snapshot(self.root)
        self.assertFalse(state["pending"])
        self.assertEqual(len(state["loot"]),1)
        self.assertEqual(state["loot"][0]["name"],self.pet["pet"])
        self.assertEqual(state["loot"][0]["count"],1)
