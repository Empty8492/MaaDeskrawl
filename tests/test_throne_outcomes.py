"""Recognition and handoff tests; all input is synthetic."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from deskrawl.throne_jobs import Jobs
from deskrawl.throne_panels import _pet_name_box, Panel


class OutcomeTests(unittest.TestCase):
    def test_pet_name_excludes_chapter_and_trailing_particles(self):
        a = np.zeros((660,790,3),dtype=np.uint8)
        a[131:140,358:487]=255
        self.assertIsNone(_pet_name_box(a))
        a[105:124,359:438]=255
        a[114:118,498:501]=230
        left, top, right, bottom = _pet_name_box(a)
        self.assertTrue(left<359 and top<105 and 438<right<498 and 124<bottom<131)

    @patch("deskrawl.throne_jobs.time.sleep")
    @patch("deskrawl.throne_jobs.time.monotonic")
    def test_slow_first_ocr_can_still_get_a_second_read_only_frame(self,clock,sleep):
        now=[100.]
        clock.side_effect=lambda:now[0]
        w=Mock()
        w.dev.hwnd=24
        w.dev.refresh.return_value={24:"panel"}
        job=Jobs(w)
        job.created=[(24,"butler")]
        job._evidence=Mock()
        def recognize(frame):
            now[0]+=13
            return Panel("butler","history",1,{"collected_total":6})
        w._identify.side_effect=recognize
        panel=job._read(24,"butler",stable=("collected_total",))
        self.assertEqual(panel.data["collected_total"],6)
        self.assertEqual(w._identify.call_count,2)
        w.dev.click.assert_not_called()
        w.dev.key.assert_not_called()
