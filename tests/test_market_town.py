"""Non-winter market alignment and full-bag return. No user captures needed."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import combat_recovery as cr, town


def market():
    im=np.zeros((1068,1920,3),np.uint8)
    im[795:889,924:1058]=(110,78,105)
    im[797:886,1084:1218]=(127,115,94)
    im[805:882,1253:1438]=(61,81,98)
    im[808:882,1480:1641]=(61,81,98)
    im[975:1018,1130:1460]=(75,95,105)
    for x in (1357,1378,1400,1422):
        im[922:944,x:x+3]=170
    return im


class OpenMarket(TestCase):
    def test_independent_anchors(self):
        p=town.roof(market())
        self.assertIsNotNone(p)
        self.assertLessEqual(abs(p[0]-1382),3)
        for y,x in ((830,990),(830,1150),(830,1340),(830,1560),(994,1270),(932,1380)):
            im=market()
            im[y-45:y+45,x-80:x+80]=0
            self.assertIsNone(town.roof(im))
        moved=np.roll(market(),-275,axis=1)
        self.assertEqual(town.roof(moved),(p[0]-275,p[1]))

    def test_full_return_resumes_sort_only_when_verified(self):
        for change in ({},{"pending_deposit":{"id":"sent"}},{"pending_item":{"id":"sent"}},
                       {"returned":True},{"route_only":True},{"merchant_checked":True},
                       {"bulk_checked":["old"]},{"new_slots":{}}):
            w=Mock(target="gray4")
            f=w.farm
            f.mode="gray4"
            f.last_count=60
            f.session=dict(stage="recover_gray",mode="gray4",recovery_from="return",
                           recovery_reason="回城读条或场景不明",previous="return",returns=1,
                           used=60,new_slots={"1":"original"},recovery_closed=[])
            f.session.update(change)
            im=market()
            f.frame.return_value=im
            with patch.object(cr,"pause"),patch.object(cr,"clear_town",return_value=True):
                cr.step(w,im)
            if not change:
                f.stash.advance.assert_called_once_with("sell",returned=True)
                self.assertEqual(f.session["new_slots"],{"1":"original"})
            else:
                self.assertNotIn("sell",[c.args[0] for c in f.stash.advance.call_args_list])
            w.dev.key.assert_not_called()
            w.dev.click.assert_not_called()
