"""A stationary item card may hide most of the slots despite a valid counter."""
from unittest import TestCase
from unittest.mock import Mock, patch

from deskrawl import merchant, rift_worker as worker


class BagHoverTests(TestCase):
    def setUp(self):
        self.farm = object.__new__(worker.SessionFarm)
        self.farm.mode = "gray4"
        self.farm.session = {"stage": "farm"}
        self.farm.dev = Mock()
        self.farm.reader = Mock()
        self.farm.battlefield = Mock(return_value=True)
        self.farm.frame = Mock(side_effect=["before-park", "after-park"])
        for name, flag in (("role",True),("repeat",True),("overlay",False)):
            self.enterContext(patch.object(worker.vis, name, return_value=flag))
        self.enterContext(patch.object(merchant,"pause"))
        self.scan=self.enterContext(patch.object(worker.rv,"stable_bag",return_value=("obscured",None)))

    def test_card_moves_only_the_pointer_then_requires_an_independent_scan(self):
        grid=object()
        self.scan.side_effect=[("obscured",None),("confirmed",grid)]
        self.assertEqual(self.farm.read_bag("initial"),("confirmed",grid))
        self.farm.dev.hover.assert_called_once_with(merchant.PARK)
        self.assertEqual([c.args[0] for c in self.scan.call_args_list], ["initial","after-park"])
        self.farm.dev.click.assert_not_called()
        self.farm.dev.key.assert_not_called()

    def test_no_input_after_space_on_route_or_for_a_valid_grid(self):
        for state in ({"stage":"farm","pickup_intent":{"before":59}},
                      {"stage":"farm","pending_item":{"slot":2}},{"stage":"full"}):
            self.farm.session=state
            self.assertIsNone(self.farm.read_bag("initial")[1])
        self.farm.session={"stage":"farm"}
        self.scan.return_value=("confirmed",object())
        self.assertIsNotNone(self.farm.read_bag("initial")[1])
        self.farm.dev.hover.assert_not_called()

    def test_one_rescan_cannot_authorize_uncertain_grid(self):
        self.assertIsNone(self.farm.read_bag("initial")[1])
        self.assertEqual(self.scan.call_count,2)
        self.farm.dev.hover.assert_called_once_with(merchant.PARK)
        self.farm.dev.key.assert_not_called()
