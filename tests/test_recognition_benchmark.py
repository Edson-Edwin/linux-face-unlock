"""A timeout counts as a rejection only after the worker compared a face."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "tools/benchmark-recognition.py"
spec = spec_from_file_location("recognition_benchmark", path)
benchmark = module_from_spec(spec)
spec.loader.exec_module(benchmark)


class WrongFaceResultTests(unittest.TestCase):
    def test_outcomes_require_valid_comparisons(self):
        rows = [
            {"exit": 0},
            {"exit": 11, "stages": {"compared_frames": 2}},
            {"exit": 11, "stages": {"frames": 30}},
            {"exit": 11, "stages": {"compared_frames": 0}},
            {"exit": 14, "stages": {"compared_frames": 1}},
        ]
        self.assertEqual(benchmark.nonmatch_results(rows), dict(
            attempts=5, false_accepts=1, observed_rejections=1, inconclusive=3))


if __name__ == "__main__":
    unittest.main()
