"""2026-12-02: a slow roster load must not multiply with phone polls.

Observed frontend cadence was 3s, while a real overview took 1.5–5.2s.
The TTL was stamped before loading, so a slow result arrived expired.
"""
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from paseo_mobile.app import BoardState


class ConnectionCacheTest(unittest.TestCase):
    def state(self):
        state = object.__new__(BoardState)
        state._cache = {}
        state._lock = threading.Lock()
        state._load_locks = {}
        return state

    def test_overlapping_clients_share_one_slow_load(self):
        state = self.state()
        count = []
        gate = threading.Event()
        def load():
            count.append(1)
            gate.wait(2)
            return {"ok": True}
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [pool.submit(state.cached, 'overview', load, 1) for _ in range(8)]
            gate.set()
            values = [j.result(3) for j in jobs]
        self.assertEqual(len(count), 1)
        self.assertTrue(all(v is values[0] for v in values))

    def test_slow_result_is_fresh_on_arrival_and_bust_reloads(self):
        state = self.state()
        calls = []
        def load():
            calls.append(1)
            time.sleep(.06)
            return len(calls)
        self.assertEqual(state.cached('overview', load, .04), 1)
        self.assertEqual(state.cached('overview', load, .04), 1)
        state.bust('overview')
        self.assertEqual(state.cached('overview', load, .04), 2)

    def test_failed_load_can_recover(self):
        state = self.state()
        with self.assertRaises(ValueError):
            state.cached('overview', lambda: (_ for _ in ()).throw(ValueError('offline')))
        self.assertEqual(state.cached('overview', lambda: 'recovered'), 'recovered')
