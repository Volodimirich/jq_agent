"""Compare jq selections to independent references from the private source files."""

import json
import re
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from jq_agent.__main__ import convert
from jq_agent.reader import PortfolioReader

DATA = Path(__file__).resolve().parents[1] / "data"


def cells(line):
    return [cell.strip().replace("**", "") for cell in line.strip("|").split("|")]


def number(value):
    return Decimal("".join(value.replace("−", "-").replace(",", ".").strip("% ₽").split()))


class SourceMetricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table = DATA / "portfolio.md"
        market = DATA / "d9_equities.json"
        if not table.exists() and not market.exists():
            raise unittest.SkipTest("Private inputs absent: data/portfolio.md and data/d9_equities.json")
        cls.lines = table.read_text(encoding="utf-8-sig").splitlines()
        cls.market = json.loads(market.read_bytes())
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        snapshot = Path(temp.name) / "snapshot.json"
        convert(table, market, snapshot)
        cls.reader = PortfolioReader(snapshot)

    def source(self, section, column):
        # Locate cells by the source heading and named column, independently of the converter.
        current = ""
        result = []
        for i, line in enumerate(self.lines):
            heading = re.match(r"^#{2,3} (D[1-8](?:\.\d+[a-z]?)?)\b", line)
            if heading:
                current = heading[1]
            if current != section or not line.startswith("|"):
                continue
            header = cells(line)
            if column not in header or i + 1 >= len(self.lines) or not re.match(r"^\|\s*:?-{3}", self.lines[i+1]):
                continue
            for j in range(i + 2, len(self.lines)):
                if not self.lines[j].startswith("|"):
                    break
                result.append(dict(zip(header, cells(self.lines[j]), strict=True)))
        self.assertTrue(result, f"Missing reference table {section} / {column}")
        return result

    def select(self, dataset, **filters):
        where = [{"path": key.replace("__", "."), "op": "eq", "value": value} for key, value in filters.items()]
        rows = []
        offset = 0
        while offset is not None:
            page = self.reader.query({"dataset": dataset, "where": where, "offset": offset, "limit": 50})
            rows.extend(rec["row"] for rec in page["records"])
            offset = page["next_offset"]
        return rows

    def test_portfolio_balance_and_scored_base(self):
        for ds, field, section, column, label, amount in [
            ("D1", "cost", "D1", "Тип", "ВСЕГО", "Сумма на Т‑0, ₽"),
            ("D5", "scored_base_rub", "D5", "Показатель", "Стоимость оценённых активов", "Значение"),
        ]:
            with self.subTest(field=field):
                expected, = [r[amount] for r in self.source(section, amount) if r[column] == label]
                found, = self.select(ds, field=field, entity__code="total", entity__scope="portfolio")
                self.assertEqual((Decimal(found["value"]), found["currency"]), (number(expected), "RUB"))

    def test_quantities_by_position_and_account(self):
        column = "Количество (как в источнике)"
        expected = [(r["ID позиции"], r["ID продукта"], r[column]) for r in self.source("D2", column)
                    if r[column] not in ("", "—", "Нет оценки")]
        found = self.select("D2", field="quantity", entity__scope="instrument")
        self.assertCountEqual([(r["entity"]["position_id"], r["entity"]["account"], r["value"]) for r in found], expected)

    def test_monthly_return_and_monetary_result(self):
        for field, column, unit in [("twr", "TWR, %", "percent"), ("result", "Доход, ₽", "money")]:
            with self.subTest(field=field):
                expected = [(r["Дата конца периода"], number(r[column]), unit) for r in self.source("D3.1", column)
                            if r[column] != "—"]
                found = self.select("D3", entity__scope="portfolio", field=field, period="month")
                self.assertCountEqual([(r["end"], Decimal(r["value"]), r["unit"]) for r in found], expected)

    def test_profile_diversification_and_annual_forecast(self):
        for ds, field, column, label, numeric in [
            ("D4", "risk_profile", "Поле", "`risk_profile`", False),
            ("D5", "diversification", "Показатель", "Диверсификация портфеля", False),
            ("D8", "forecast_return_pct", "Поле", "`forecast_return_pct`", True),
        ]:
            with self.subTest(field=field):
                expected, = [r["Значение"] for r in self.source(ds, "Значение") if label in r[column]]
                found, = self.select(ds, field=field, entity__scope="portfolio", period=None)
                if numeric:
                    self.assertEqual((Decimal(found["value"]), found["rate_basis"]), (number(expected), "annual"))
                else:
                    self.assertEqual(found["value"], expected)

    def test_position_liquidity(self):
        expected = [(r["ID"], r["Ликвидность"]) for r in self.source("D6", "Ликвидность")
                    if r["Ликвидность"] not in ("", "Нет оценки", "—")]
        found = self.select("D6", field="liquidity", entity__scope="instrument")
        self.assertCountEqual([(r["entity"]["id"], r["value"]) for r in found], expected)

    def test_benchmarks_ytd(self):
        expected = []
        for r in self.source("D7", "Бенчмарк"):
            column, = [name for name in r if name.startswith("YTD ")]
            if r[column] != "—":
                expected.append((r["Код"], number(r[column])))
        found = self.select("D7", field="ytd_change_pct", period="ytd")
        self.assertCountEqual([(r["entity"]["code"], Decimal(r["value"])) for r in found], expected)

    def test_market_price_and_lot_by_ticker(self):
        for ticker in {row["ticker"] for row in self.market["instruments"]}:
            with self.subTest(ticker=ticker):
                expected = [r for r in self.market["instruments"] if r["ticker"] == ticker]
                found = self.select("D9", ticker=ticker)
                self.assertCountEqual([(r["instrument_id"], r["price"], r["lot_size"]) for r in found],
                                      [(r["instrument_id"], r["price"], r["lot_size"]) for r in expected])

    def test_reference_selections_have_values_on_local_snapshot(self):
        from jq_agent.control20 import run

        as_of = self.reader.market_metadata["as_of"]
        report = run(self.reader, as_of)
        for case in report["questions"]:
            with self.subTest(question=case["id"]):
                self.assertEqual(case["missing_selections"], [])
                for name in case["reads"]:
                    selection = report["selections"][name]
                    for item in selection["records"]:
                        row = item["row"]
                        self.assertTrue(item["pointer"])
                        if selection["pages"][0]["dataset"] == "D9":
                            self.assertIsNotNone(row["price"])
                        else:
                            self.assertNotIn(row["value"], (None, "", "—", "Нет оценки"))
