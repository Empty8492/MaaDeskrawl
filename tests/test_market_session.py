"""The board may read prices often but can only fetch on startup or explicit request."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from deskrawl.desktop_board import BoardAPI
from deskrawl.harvest_book import HarvestBook
from deskrawl.market_catalog import catalog
from deskrawl.market_quotes import Prices, Target, target_for


def sample(index, name="金条"):
    return dict(id=str(index),batch="test",name=name,quality="传奇",kind="材料",
                slot=1,when="2026-12-29T09:09:00",count=1)


def result(t):
    return dict(state="priced",hash=t.exact,price="¥0.22",at=time.time())


class SessionTests(TestCase):
    def test_no_other_trigger_including_incoming_loot_or_elapsed_time(self):
        with TemporaryDirectory() as tmp:
            book=HarvestBook(Path(tmp),online=True)
            price=book.prices
            price._lookup=Mock(side_effect=result)
            data=dict(items=[sample(1),sample(2)],warnings=[])
            book.snapshot(data)
            price.thread.join(4)
            self.assertEqual(price._lookup.call_count,1)
            self.assertEqual(price.status()['done'],1)
            data["items"]=[*data['items'],sample(3,"开光石"),sample(4)]
            with patch("deskrawl.market_quotes.time.time",return_value=time.time()+7*86400):
                for _ in range(30):rows=book.snapshot(data)
                self.assertTrue(rows[3]['market']['above_threshold'])
                self.assertEqual(rows[2]['market']['label'],'待更新')
                self.assertEqual(price._lookup.call_count,1)
            self.assertTrue(book.refresh_all()['ok'])
            price.thread.join(4)
            self.assertEqual(price._lookup.call_count,3)
            self.assertEqual(price.status()['total'],2)
            self.assertTrue(book.snapshot(data)[2]['market']['above_threshold'])
            self.assertTrue(book.refresh(['1'])['ok'])
            price.thread.join(4)
            self.assertEqual(price._lookup.call_count,4)
            self.assertEqual(price.status()['total'],1)
            again=HarvestBook(Path(tmp),online=True)
            again.prices._lookup=Mock(side_effect=result)
            again.snapshot(data)
            again.prices.thread.join(4)
            self.assertEqual(again.prices._lookup.call_count,2)

    def test_initial_empty_list_does_not_autofetch_future_entries(self):
        with TemporaryDirectory() as tmp:
            b=HarvestBook(Path(tmp),online=True)
            b.prices._lookup=Mock(side_effect=result)
            b.snapshot(dict(items=[],warnings=[]))
            row,=b.snapshot(dict(items=[sample(1)],warnings=[]))
            self.assertEqual(row['market']['state'],'unknown')
            b.prices._lookup.assert_not_called()

    def test_busy_guard_and_whole_list_longer_than_one_queue_page(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            book=HarvestBook(root,online=True)
            p=book.prices
            book.targets={str(i):Target(4623570,n,exact=n) for i,n in enumerate(
                sorted(catalog('deskrawl').hashes)[:82])}
            wait=threading.Event()
            def blocking(t):
                wait.wait(4)
                return result(t)
            p._lookup=Mock(side_effect=blocking)
            with patch("deskrawl.market_quotes.atomic"):
                self.assertTrue(book.refresh_all()['ok'])
                try:
                    self.assertTrue(p.status()['running'])
                    self.assertFalse(book.refresh_all()['ok'])
                    self.assertFalse(book.refresh(['1'])['ok'])
                finally:
                    wait.set()
                    p.thread.join(5)
            self.assertEqual(p._lookup.call_count,82)
            self.assertEqual(p.status()['failed'],0)
            self.assertEqual(p.status()['done'],82)
            self.assertFalse(p.status()['running'])

    def test_rate_limit_keeps_cached_price_without_automatic_retry(self):
        with TemporaryDirectory() as tmp:
            p=Prices(Path(tmp),online=True)
            t=target_for(dict(game='deskrawl',name='金条'))
            other=target_for(dict(game='deskrawl',name='开光石'))
            p.entries[t.key]=result(t)
            p._lookup=Mock(side_effect=HTTPError("https://steamcommunity.com",429,"limited",{},None))
            p.update([t,other],startup=True)
            p.thread.join(3)
            self.assertEqual(p.status()['failed'],2)
            self.assertTrue(p.status()['limited'])
            q=p.display(t)
            self.assertEqual(q['state'],'stale')
            self.assertEqual(q['price'],'¥0.22')
            self.assertFalse(q['above_threshold'])
            p.cooldown=0
            self.assertEqual(p.update([t],startup=True),0)
            p._lookup.assert_called_once()

    def test_readonly_does_not_expose_network(self):
        with TemporaryDirectory() as tmp:
            api=BoardAPI(Path(tmp),readonly=True)
            self.assertFalse(api.refresh_market_all()['ok'])
            self.assertFalse(api.refresh_market(['test'])['ok'])
            self.assertFalse(api.snapshot()['data']['market_update']['running'])
