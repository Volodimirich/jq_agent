"""One acceptance test per question, using the queries chosen by the model."""

import json
import tempfile
import unittest
from pathlib import Path

from jq_agent.__main__ import convert
from jq_agent.control20 import BASKET, read_selection, replay_case, replay_pages, run
from jq_agent.reader import PortfolioReader

DATA = Path(__file__).resolve().parents[1] / "data"
TABLE = DATA / "portfolio.md"
MARKET = DATA / "d9_equities.json"
TRACES = DATA / "traces"


@unittest.skipUnless(TABLE.exists() or MARKET.exists() or TRACES.exists(), "Закрытые данные и журналы не переданы")
class PortfolioTraceTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        snapshot = Path(temp.name) / "snapshot.json"
        convert(TABLE, MARKET, snapshot)
        cls.reader = PortfolioReader(snapshot)
        cls.report = run(cls.reader, cls.reader.market_metadata["as_of"])


class RetrievalQualityTests(PortfolioTraceTestCase):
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


def has_focused_read(pages, needed):
    """Allow pagination and exploration, but require one complete, selective query."""
    by_filter = {}
    for page in pages:
        if page["total_matches"] != len(needed):
            continue
        key = json.dumps(page["query"]["where"], sort_keys=True)
        pointers = by_filter.setdefault(key, set())
        pointers.update(item["pointer"] for item in page["records"])
    return any(pointers == needed for pointers in by_filter.values())


def trace_aspect(question_id, title, definitions, *, focused=False):
    """For research questions, relevant evidence may come from several reads."""
    def test(self):
        case = self.report["questions"][question_id - 1]
        path = TRACES / f"q{question_id:02d}.json"
        pages = list(replay_pages(self.reader, case, path))
        problems = []
        for dataset, filters in definitions:
            reference = read_selection(self.reader, {"dataset": dataset, "filters": filters},
                                       self.report["as_of"])
            needed = {item["pointer"] for item in reference["records"]}
            self.assertTrue(needed, f"Пустой эталон {dataset} {filters}")
            selected = [p for p in pages if p["query"]["dataset"] == dataset]
            observed = {item["pointer"] for p in selected for item in p["records"]}
            missing = needed - observed
            if missing:
                problems.append(f"{dataset} {filters} — пропущено {len(missing)} из {len(needed)} строк")
            elif focused and not has_focused_read(selected, needed):
                sizes = [p["total_matches"] for p in selected]
                problems.append(f"{dataset} — все {len(needed)} нужные строки прочитаны, "
                                f"точной выборки нет. Размеры выборок: {sizes}")
        self.assertFalse(problems, title + "\n" + "\n".join(problems))
    test.__doc__ = title
    return test


# Each diagnostic tests a specific property of a recorded model decision.
# A wide exploratory read is allowed before a precise lookup.
class TraceAspectTests(PortfolioTraceTestCase):
    test_q01_portfolio_only = trace_aspect(1, "Отдельная выборка общей стоимости без вложенных продуктов",
        [("D1", {"field": "cost", "entity.scope": "portfolio"})], focused=True)
    test_q02_ytd_return_only = trace_aspect(2, "Отдельная выборка TWR портфеля с начала года",
        [("D3", {"field": "twr", "entity.scope": "portfolio", "period": "ytd"})], focused=True)
    test_q03_ytd_result_only = trace_aspect(3, "Отдельная выборка денежного результата с начала года",
        [("D3", {"field": "result", "entity.scope": "portfolio", "period": "ytd"})], focused=True)
    test_q05_requested_ticker_only = trace_aspect(5, "Отдельная выборка количества бумаг запрошенного тикера",
        [("D2", {"field": "quantity", "entity.code": "SBER"})], focused=True)
    test_q14_issuer_threshold = trace_aspect(14, "Статус концентрации эмитента для оценки продажи",
        [("D5", {"field": "group_threshold_status", "entity.code": "issuer/Сбербанк России"})])
    test_q16_sale_context = trace_aspect(16, "Базы сценария полной продажи: весь портфель и класс акций",
        [("D1", {"field": "cost", "entity.scope": "portfolio"}),
         ("D5", {"field": "group_amount_rub", "entity.code": "asset_class/Акции"})])
    test_q18_broker_cash = trace_aspect(18, "Денежные остатки для сценария покупки за средства на брокерских счетах",
        [("D6", {"field": "amount_rub", "entity.is_free_broker_cash": True})])
    test_q19_cash_and_liquid_assets = trace_aspect(19, "Брокерские деньги и суммы позиций высокой ликвидности",
        [("D6", {"field": "amount_rub", "entity.is_free_broker_cash": True}),
         ("D6", {"field": "amount_rub", "entity.category": "Высокий уровень", "entity.score_status": "Скоринг"})])


class SelectivityScoringTests(unittest.TestCase):
    """Small public counterexamples for the quality metric itself."""

    def page(self, ticker, total, *pointers):
        return {"query": {"where": [{"path": "entity.code", "op": "eq", "value": ticker}]},
                "total_matches": total, "records": [{"pointer": p} for p in pointers]}

    def test_first_page_of_broad_read_is_not_selective(self):
        self.assertFalse(has_focused_read([self.page("GROUP", 10, "a")], {"a"}))

    def test_complete_pagination_after_exploration(self):
        pages = [self.page("GROUP", 10, "x"), self.page("TOY", 2, "a"), self.page("TOY", 2, "b")]
        self.assertTrue(has_focused_read(pages, {"a", "b"}))

    def test_two_incomplete_filters_do_not_make_one_precise_query(self):
        pages = [self.page("FIRST", 2, "a"), self.page("SECOND", 2, "b")]
        self.assertFalse(has_focused_read(pages, {"a", "b"}))
