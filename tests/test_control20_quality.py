"""One acceptance test per question, using the queries chosen by the model."""

import tempfile
import unittest
from pathlib import Path

from jq_agent.__main__ import convert
from jq_agent.control20 import BASKET, replay_case, run
from jq_agent.reader import PortfolioReader

DATA = Path(__file__).resolve().parents[1] / "data"
TABLE = DATA / "portfolio.md"
MARKET = DATA / "d9_equities.json"
TRACES = DATA / "traces"


@unittest.skipUnless(TABLE.exists() or MARKET.exists() or TRACES.exists(), "Закрытые данные и журналы не переданы")
class RetrievalQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        snapshot = Path(temp.name) / "snapshot.json"
        convert(TABLE, MARKET, snapshot)
        cls.reader = PortfolioReader(snapshot)
        cls.report = run(cls.reader, cls.reader.market_metadata["as_of"])

    def check_retrieval(self, case):
        path = TRACES / f"q{case['id']:02d}.json"
        self.assertTrue(path.is_file(), f"Отсутствует журнал {path}")
        result = replay_case(self.reader, self.report, case, path)
        missing = [f"{gap['selection']} ({len(gap['missing_pointers'])} строк)"
                   for gap in result["gaps"]]
        self.assertEqual(result["status"], "FULL",
                         f"{case['question']} | Пропуски: {', '.join(case['missing_selections'] + missing)}")


def question_test(case):
    def test(self):
        self.check_retrieval(self.report["questions"][case["id"] - 1])
    test.__doc__ = case["question"]
    return test


for question in BASKET["questions"]:
    setattr(RetrievalQualityTests, f"test_question_{question['id']:02d}", question_test(question))
