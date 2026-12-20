from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from services.api.inventory import Conflict, connect, initialize, transition


class InventoryTest(unittest.TestCase):
    def test_concurrent_claim_retry_and_reconciliation(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite"
            initialize(path)
            with closing(connect(path)) as conn, conn:
                conn.execute("INSERT INTO resources VALUES ('kit', 1, 0)")
                conn.executemany(
                    "INSERT INTO offers VALUES (?, 'kit', ?, 1, ?, 'offered')",
                    [(key, key, int(time.time())+60) for key in ("a", "b")],
                )

            def claim(key):
                try:
                    transition(path, key, key, "accept")
                    return key
                except Conflict:
                    return None

            with ThreadPoolExecutor(max_workers=2) as executor:
                winners = [key for key in executor.map(claim, ("a", "b")) if key]
            self.assertEqual(len(winners), 1)
            winner = winners[0]
            self.assertEqual(claim(winner), winner)
            with closing(connect(path)) as conn:
                self.assertEqual(conn.execute("SELECT available,reserved FROM resources").fetchone(), (0, 1))
            transition(path, winner, winner, "submit")
            for _ in range(2):
                transition(path, winner, "coordinator", "verify", coordinator=True)
            with closing(connect(path)) as conn:
                self.assertEqual(conn.execute("SELECT available,reserved FROM resources").fetchone(), (0, 0))
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 3)
