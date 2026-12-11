import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def source_table():
    """Invented single-account case. Column order follows the curated import format."""
    parts = []

    def table(section, first_header, rows, second_header="x"):
        width = len(rows[0])
        parts.extend([f"## {section}", "|" + "|".join([first_header, second_header] + ["x"] * (width - 2)) + "|",
                      "|" + "|".join(["---"] * width) + "|"])
        parts.extend("|" + "|".join(row) + "|" for row in rows)
        parts.append("")

    table("D1", "Тип", [["ВСЕГО", "42,50", "да", "да"]])
    table("D1", "ID", [["DEMO-P", "Demo", "Инвестиции", "42,50", "RUB", "42,50", "1", "demo"]])
    table("D2", "ID позиции", [["IDEMO", "DEMO-P", "Demo", "Toy", "DEMO-ISIN", "TOY", "2 шт", "42,50", "Есть"]])
    table("D2", "ID счёта", [["DEMO-P", "Demo", "42,50", "42,50", "0"]])
    day = "2030-01-31"
    table("D3.1", "Дата конца периода", [[day] + ["1"] * 8])
    parts.append("**С начала года (демо): доход 1; TWR 1; пополнения 1; выводы 1; выплаты 1; переоценка 1**")
    table("D3.2", "Группа", [["Инвестиции", day] + ["1"] * 7])
    table("D3.2", "Группа", [["Инвестиции"] + ["1"] * 6])
    table("D3.3", "ID продукта", [["DEMO-P", "Demo", day, "42,50", "1", "1"]])
    table("D3.4", "ID", [["DEMO-P", "Demo", "1/1", "1", "1"]])
    table("D3.5", "ID позиции", [["IDEMO", "DEMO-P", "Toy", "DEMO-ISIN", day, "42,50", "1", "1"]])
    table("D3.5a", "ID", [["IDEMO", "Demo", "Toy", "toy; demo"]])
    table("D3.5b", "ID", [["IDEMO", "DEMO-P", "Demo", "1/1", "1", "1"]])
    table("D3.6", "ID продукта", [["DEMO-P", "Demo", day] + ["1"] * 4])
    table("D3.7", "ID", [["DEMO-P", "Demo", "1"] + ["1"] * 4])
    table("D4", "Поле", [["`risk_profile`", "Demo"]])
    table("D5", "Показатель", [["Риск портфеля", "Demo"]])
    table("D5", "Тип", [["i", "5"], ["a", "6"], ["c", "7"]], second_header="Ориентир")
    for group in range(6):
        table("D5", "Группа", [[f"demo-{group}", "42,50", "100", "1", "Demo"]])
    table("D6", "ID", [["IDEMO", "DEMO-P", "Toy", "42,50", "r", "l", "i", "a", "c", "Есть"]])
    table("D7", "Код", [["INDEX", "Index", "demo", "1", "1"]])
    table("D8", "Поле", [["`forecast_return_pct`", "3"]])
    return "\n".join(parts)


def synthetic_market():
    instrument = dict.fromkeys(("instrument_id", "ticker", "instrument", "issuer", "asset_class", "sector",
                                "currency", "risk", "liquidity"), "TOY")
    instrument.update(price=21.25, lot_cost=21.25, lot_size=1, expected_return_pct=None, maturity_date=None)
    return dict(dataset_id="D9", dataset_name="Demo", source_type="synthetic", as_of="2030-01-31",
                forecast_horizon_months=12, expected_return_definition="demo", integration_note="demo",
                price_definition="demo", lot_size_definition="demo", instruments=[instrument])


class HandoffTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.table = self.root / "table.md"
        self.market = self.root / "market.json"
        self.result = self.root / "snapshot.json"
        self.table.write_text(source_table(), encoding="utf-8-sig")
        self.market.write_text(json.dumps(synthetic_market()))

    def cli(self, *args, check=True):
        return subprocess.run([sys.executable, "-m", "jq_agent", *args], text=True, capture_output=True, check=check)

    def convert(self):
        self.cli("convert", self.table, self.market, self.result)

    def test_convert_all_sections_and_value_precision(self):
        self.convert()
        doc = json.loads(self.result.read_bytes())
        self.assertEqual(set(doc), {f"D{i}" for i in range(1, 10)})
        self.assertTrue(all(doc.values()))
        row = next(r for r in doc["D2"] if r["field"] == "current_value")
        self.assertEqual((row["value"], row["entity"]["product_id"]), ("42.50", "DEMO-P"))
        self.assertTrue(row["source_pointer"].startswith("/lines/"))
        self.assertEqual(doc["D9"], synthetic_market())

    def test_query_pagination_empty_and_invalid_filter(self):
        self.convert()
        query = dict(dataset="D2", where=[], offset=0, limit=1)
        def run(**changes):
            return json.loads(self.cli("query", self.result, json.dumps(query | changes)).stdout)
        a, b = run(), run(offset=1)
        self.assertEqual(a["next_offset"], 1)
        self.assertNotEqual(a["records"][0]["pointer"], b["records"][0]["pointer"])
        f = {"path": "ticker", "op": "eq", "value": "TOY"}
        self.assertEqual(run(dataset="D9", where=[f])["records"][0]["row"]["price"], 21.25)
        self.assertEqual(run(dataset="D9", where=[f | {"value": "ABSENT"}])["records"], [])
        invalid = self.cli("query", self.result, json.dumps(query | {"where": [f]}), check=False)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("unknown filter path", invalid.stderr)

    def test_discover_then_read(self):
        self.convert()
        self.assertEqual(len(json.loads(self.cli("catalog").stdout)), 9)
        schema = json.loads(self.cli("describe", self.result, "D2").stdout)
        self.assertIn("instrument", schema["observed_field_scope_period"]["quantity"])
        self.assertNotIn("D5Observation", schema["schema"]["$defs"])

    def test_date_range_excludes_undated_rows(self):
        self.convert()
        query = dict(dataset="D3", where=[
            {"path": "start", "op": "ge", "value": "2030-01-01"},
            {"path": "period", "op": "eq", "value": "month"},
            {"path": "entity.scope", "op": "eq", "value": "portfolio"},
        ], offset=0, limit=50)
        result = json.loads(self.cli("query", self.result, json.dumps(query)).stdout)
        self.assertGreater(result["total_matches"], 0)
        self.assertTrue(all(rec["row"]["period"] == "month" for rec in result["records"]))
        query["where"][0]["value"] = "2030-02-01"
        self.assertEqual(json.loads(self.cli("query", self.result, json.dumps(query)).stdout)["total_matches"], 0)

    def test_control_basket_reports_missing_sber_and_filters_date(self):
        from jq_agent.control20 import run
        from jq_agent.reader import PortfolioReader

        self.convert()
        report = run(PortfolioReader(self.result), "2030-01-31")
        self.assertEqual([q["id"] for q in report["questions"]], list(range(1, 21)))
        self.assertEqual(report["questions"][0]["missing_selections"], [])
        self.assertEqual(report["questions"][4]["missing_selections"], ["quantity"])
        self.assertEqual(report["selections"]["portfolio"]["records"][0]["row"]["value"], "42.50")
        prior = run(PortfolioReader(self.result), "2030-01-30")
        for key in ("portfolio", "capital_changes", "market_card"):
            self.assertEqual(prior["selections"][key]["records"], [])

    def test_replay_checks_which_rows_were_read(self):
        from jq_agent.control20 import BASKET, replay, run
        from jq_agent.reader import PortfolioReader

        self.convert()
        reader = PortfolioReader(self.result)
        report = run(reader, "2030-01-31")
        portfolio = report["selections"]["portfolio"]["pages"][0]
        for case in BASKET["questions"]:
            trace = {"id": case["id"], "question": case["question"], "calls": [{"query": portfolio}]}
            self.result.with_name(f"q{case['id']:02d}.json").write_text(json.dumps(trace))
        replay(reader, report, self.result.parent)
        statuses = {case["id"]: case["replay"]["status"] for case in report["questions"]}
        self.assertEqual(statuses[1], "FULL")
        self.assertEqual(statuses[3], "MISSED")
        self.assertEqual(statuses[5], "REFERENCE_INCOMPLETE")
        self.assertGreater(len(report["questions"][2]["replay"]["gaps"]), 0)

    def test_invalid_conversion_preserves_previous_snapshot(self):
        self.convert()
        previous = self.result.read_bytes()
        self.market.write_text("{}")
        self.assertNotEqual(self.cli("convert", self.table, self.market, self.result, check=False).returncode, 0)
        self.assertEqual(self.result.read_bytes(), previous)
