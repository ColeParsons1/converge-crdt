import contextlib
import io
import unittest

from converge import bench


class TestBench(unittest.TestCase):
    def test_every_type_reports_numbers(self):
        for name in bench.TYPES:
            with self.subTest(name=name):
                r = bench.bench_type(name, ops=300, seed=1)
                self.assertGreater(r["ops_per_sec"], 0)
                self.assertGreater(r["merges_per_sec"], 0)
                self.assertGreater(r["state_bytes"], 10)

    def test_state_size_is_deterministic(self):
        a = bench.bench_type("orset", ops=400, seed=3)["state_bytes"]
        b = bench.bench_type("orset", ops=400, seed=3)["state_bytes"]
        self.assertEqual(a, b)

    def test_cli_table_and_validation(self):
        out = io.StringIO()
        self.assertEqual(bench.main(["--ops", "200", "--kind", "rga"], out=out), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0].split(), ["type", "ops/sec", "merges/sec", "state", "bytes"])
        self.assertTrue(lines[1].startswith("rga"))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            bench.main(["--ops", "0"])


if __name__ == "__main__":
    unittest.main()
