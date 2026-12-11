"""Read the curated AIRI Markdown tables through the existing evidence contract."""

from __future__ import annotations

import calendar
import hashlib
import re
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

MISSING = {"", "—", "Нет оценки"}
PRODUCT_CODES = {
    "Инвестиции": "investments",
    "Накопления": "accumulations",
    "Пенсионные накопления": "pensions",
    "Карты": "cards",
}
FLOWS = ("contributions", "withdrawals", "payments", "revaluation")
HISTORY = ("historical_balance_rub", "result", "twr")
SCORE_SECTIONS = ("risk", "liquidity", "issuer", "asset_class", "currency", "payments")
SCORE_NOTE = "Оценки скоринга условно относятся к Т‑0 на тестовом стенде."
IMOEX_RECONSTRUCTED_MONTHS = {1, 2, 3}

type Row = tuple[int, list[str]]
type Table = tuple[str, list[str], list[Row]]


def _columns(line: str) -> list[str]:
    return [cell.strip().replace("**", "").strip() for cell in line.strip().strip("|").split("|")]


def _tables(lines: list[str]) -> list[Table]:
    section = ""
    tables = []
    for index, line in enumerate(lines):
        heading = re.match(r"^#{2,3} (D[1-8](?:\.\d+[a-z]?)?)\b", line)
        if heading:
            section = heading[1]
        if not section or not line.startswith("|") or index + 1 == len(lines):
            continue
        separator = _columns(lines[index + 1])
        if not separator or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator):
            continue
        headers = _columns(line)
        rows = []
        for number in range(index + 2, len(lines)):
            if not lines[number].startswith("|"):
                break
            values = _columns(lines[number])
            if len(values) != len(headers):
                message = f"Invalid table width at line {number + 1}"
                raise ValueError(message)
            rows.append((number + 1, values))
        if len(separator) != len(headers) or not rows:
            message = f"Invalid table at line {index + 1}"
            raise ValueError(message)
        tables.append((section, headers, rows))
    return tables


def _number(text: str) -> str:
    value = Decimal(re.sub(r"[\s%₽]", "", text).replace("−", "-").replace(",", "."))
    if not value.is_finite():
        message = "Non-finite value in portfolio table"
        raise ValueError(message)
    return str(value)


def _entity(scope: str, identifier: str, name: str, **fields: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"scope": scope, "id": identifier, "code": identifier, "name": name, **fields}


class TablePortfolio:
    """D1–D8 from one immutable table file. No reads from the underlying JSON."""

    def __init__(self, path: Path) -> None:
        raw = path.read_bytes()
        self.lines = raw.decode("utf-8-sig").splitlines()
        self.metadata = {
            "source": "portfolio_table",
            "filename": path.name,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "adapter_version": "portfolio_table/1",
            "retrieved_at": datetime.now(UTC).isoformat(),
        }
        self.tables = _tables(self.lines)
        self.records: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.products: dict[str, dict[str, Any]] = {}
        self.positions: dict[str, dict[str, Any]] = {}
        dates = [date.fromisoformat(row[0]) for _, row in self.rows("D3.1", "Дата конца периода")]
        self.as_of = max(dates).isoformat()
        self.start = min(dates).replace(day=1).isoformat()
        self._load_balances()
        self._load_history()
        self._load_scores()
        self._load_benchmarks()
        self._validate_keys()

    def rows(self, section: str, first_column: str) -> list[Row]:
        for key, header, rows in self.tables:
            if section == key and first_column == header[0]:
                return rows
        message = f"Missing portfolio table {section} / {first_column}"
        raise ValueError(message)

    def _add(  # noqa: PLR0913 -- explicit evidence metadata.
        self,
        dataset: str,
        line: int,
        field: str,
        text: str,
        entity: dict,
        *,
        unit: str | None = None,
        currency: str | None = None,
        day: str | None = None,
        period: str | None = None,
        method: str | None = None,
        note: str | None = None,
        basis: dict[str, str] | None = None,
    ) -> None:
        if text in MISSING and not (field == "score_status" and text == "Нет оценки"):
            return
        as_of = day or self.as_of
        start = self.start if period == "ytd" else as_of[:7] + "-01" if period == "month" else None
        limitations = [note] if note else []
        if dataset in {"D4", "D5", "D6", "D8"}:
            limitations.append(SCORE_NOTE)
        self.records[dataset].append(
            {
                **self.metadata,
                **(basis or {}),
                "field": field,
                "value": _number(text) if unit else text,
                "value_type": "decimal" if unit else "text",
                "unit": unit,
                "currency": currency,
                "entity": entity,
                "as_of": as_of,
                "period": period,
                "start": start,
                "end": as_of if period else None,
                "method": method,
                "source_pointer": f"/lines/{line}/{field}" + (f"/{as_of}/{period}" if period else ""),
                "limitations": limitations,
                "transform": "curated_table",
            }
        )

    def _load_balances(self) -> None:
        for line, (name, amount, in_balance, in_returns) in self.rows("D1", "Тип"):
            identifier = PRODUCT_CODES.get(name, "total")
            entity = _entity("portfolio" if name == "ВСЕГО" else "product_type", identifier, name)
            self._add("D1", line, "cost", amount, entity, unit="money", currency="RUB")
            self._add("D1", line, "included_in_total", in_balance, entity)
            self._add("D1", line, "included_in_returns", in_returns, entity)
        for line, (pid, name, kind, rub, currency, native, children, source) in self.rows("D1", "ID"):
            entity = _entity(
                "product",
                pid,
                name,
                product_type=PRODUCT_CODES[kind],
                product_id=pid,
                child_positions=int(children),
                original_source=source.strip("`"),
                is_cash_account=kind in {"Накопления", "Карты"} and children == "0",
            )
            self.products[pid] = entity
            for field, value in (("name", name), ("product_type", kind), ("currency", currency)):
                self._add("D1", line, field, value, entity)
            self._add("D1", line, "cost", rub, entity, unit="money", currency="RUB")
            self._add("D1", line, "amount", native, entity, unit="money", currency=currency)
            self._add("D1", line, "child_positions", children, entity, unit="number")
        for line, (iid, pid, _account, name, isin, code, quantity, rub, score) in self.rows("D2", "ID позиции"):
            entity = _entity(
                "instrument", iid, name, account=pid, product_id=pid, position_id=iid, isin=isin, score_status=score
            )
            entity["code"] = code if code not in MISSING else iid
            self.positions[iid] = entity
            self._add("D2", line, "instrument", name, entity)
            self._add("D2", line, "quantity", quantity, entity)
            self._add("D2", line, "current_value", rub, entity, unit="money", currency="RUB")
            self._add("D2", line, "score_status", score, entity)
        for line, (pid, _account, *values) in self.rows("D2", "ID счёта"):
            fields = ("account_amount_rub", "positions_total_rub", "positions_minus_account_rub")
            for field, value in zip(fields, values, strict=True):
                self._add("D2", line, field, value, self.products[pid], unit="money", currency="RUB")

    def _history(  # noqa: PLR0913 -- evidence row carries the exact period.
        self,
        line: int,
        fields: tuple[str, ...],
        values: list[str],
        entity: dict,
        *,
        day: str | None = None,
        period: str = "month",
    ) -> None:
        for field, value in zip(fields, values, strict=True):
            if value.startswith("Неполный ряд"):
                continue
            arguments: dict[str, Any] = {"unit": "percent", "method": "twr"} if field == "twr" else {"unit": "money", "currency": "RUB"}
            self._add("D3", line, field, value, entity, day=day, period=period, **arguments)
        if period == "month" and "historical_balance_rub" in fields:
            self._add("D3", line, "period", day or self.as_of, entity, day=day, period=period)

    def _history_total(self, line: int, months: str, values: list[str], entity: dict) -> None:
        observed, expected = months.split("/")
        self._add("D3", line, "return_coverage_months", observed, entity, period="ytd", unit="number")
        self._add("D3", line, "return_expected_months", expected, entity, period="ytd", unit="number")
        if observed == expected:
            self._history(line, ("result", "twr"), values, entity, period="ytd")
        elif values[0].startswith("Неполный ряд:"):
            self._add(
                "D3",
                line,
                "partial_income_rub",
                values[0].split(":", 1)[1].strip(),
                entity,
                period="ytd",
                unit="money",
                currency="RUB",
                note="Сумма только по имеющимся месяцам. Полный доход за интервал не установлен.",
            )

    def _load_portfolio_history(self) -> None:
        portfolio = _entity("portfolio", "total", "Весь портфель")
        for line, (day, *values) in self.rows("D3.1", "Дата конца периода"):
            self._history(line, (*HISTORY, *FLOWS, "capital_change"), values, portfolio, day=day)
        totals = ("доход", "TWR", "пополнения", "выводы", "выплаты", "переоценка")
        total_line, total_text = next((i, t) for i, t in enumerate(self.lines, 1) if t.startswith("**С начала года ("))
        total_values = []
        for key in totals:
            match = re.search(rf"\b{key} ([+−\-\d ,\.]+)", total_text)
            if match is None:
                message = f"Missing portfolio total {key} at line {total_line}"
                raise ValueError(message)
            total_values.append(match[1].strip())
        total_fields = ("result", "twr", *FLOWS)
        self._history(total_line, total_fields, total_values, portfolio, period="ytd")
        for line, (group, day, *values) in self.rows("D3.2", "Группа"):
            entity = _entity("product_type", PRODUCT_CODES[group], group)
            self._history(line, (*HISTORY, *FLOWS), values, entity, day=day)
        group_tables = [rows for key, head, rows in self.tables if key == "D3.2" and head[0] == "Группа"]
        for line, (group, *values) in group_tables[1]:
            self._history(
                line, total_fields, values, _entity("product_type", PRODUCT_CODES[group], group), period="ytd"
            )

    def _load_history(self) -> None:
        self._load_portfolio_history()
        for line, (pid, name, day, *values) in self.rows("D3.3", "ID продукта"):
            entity = self.products.setdefault(pid, _entity("product", pid, name, product_id=pid))
            self._history(line, HISTORY, values, entity, day=day)
        for line, (pid, _name, months, *values) in self.rows("D3.4", "ID"):
            self._history_total(line, months, values, self.products[pid])
        history_positions = dict(self.positions)
        aliases = {row[0]: (line, row[3]) for line, row in self.rows("D3.5a", "ID")}
        for line, (iid, pid, name, security, day, *values) in self.rows("D3.5", "ID позиции"):
            entity = history_positions.setdefault(
                iid,
                _entity("instrument", iid, name, isin=security, account=pid, product_id=pid, position_id=iid),
            )
            if iid in aliases and "aliases" not in entity:
                alias_line, names = aliases[iid]
                entity = {**entity, "aliases": [item.strip() for item in names.split(";")]}
                history_positions[iid] = entity
                self._add("D3", alias_line, "instrument_aliases", names, entity, period="ytd")
            self._history(line, HISTORY, values, entity, day=day)
        for line, (iid, _pid, _name, months, *values) in self.rows("D3.5b", "ID"):
            self._history_total(line, months, values, history_positions[iid])
        for line, (pid, _name, day, *values) in self.rows("D3.6", "ID продукта"):
            self._history(line, FLOWS, values, self.products[pid], day=day)
        for line, (pid, _name, months, *values) in self.rows("D3.7", "ID"):
            entity = self.products[pid]
            self._add("D3", line, "flow_coverage_months", months, entity, period="ytd", unit="number")
            self._history(line, FLOWS, values, entity, period="ytd")

    def _load_scores(self) -> None:  # noqa: C901 -- independent score slices.
        portfolio = _entity("portfolio", "total", "Весь портфель")
        for line, (label, value) in self.rows("D4", "Поле"):
            field = label.split("`")[1]
            self._add("D4", line, field, value, portfolio)
            if field == "risk_alignment":
                self._add("D5", line, "risk", value, _entity("portfolio", "risk_alignment", "Соответствие профилю"))
        score_fields = {
            "Риск портфеля": "risk",
            "Ликвидность портфеля": "liquidity",
            "Диверсификация портфеля": "diversification",
            "Стоимость оценённых активов": "scored_base_rub",
            "Количество оценённых позиций": "scored_positions",
        }
        for line, (label, value) in self.rows("D5", "Показатель"):
            field = score_fields[label]
            unit = {"scored_base_rub": "money", "scored_positions": "number"}.get(field)
            self._add("D5", line, field, value, portfolio, unit=unit, currency="RUB" if unit == "money" else None)
        threshold = next(rows for key, head, rows in self.tables if key == "D5" and head[1] == "Ориентир")
        for section, (line, (_label, value)) in zip(SCORE_SECTIONS[2:5], threshold, strict=True):
            entity = _entity("portfolio", f"threshold/{section}", section, section=section)
            self._add("D5", line, "concentration_threshold_pct", value, entity, unit="percent")
        groups = [rows for key, head, rows in self.tables if key == "D5" and head[0] == "Группа"]
        for section, rows in zip(SCORE_SECTIONS, groups, strict=True):
            for line, (name, amount, share, count, status) in rows:
                entity = _entity(
                    "portfolio",
                    f"{section}/{name}",
                    name,
                    section=section,
                    scored_positions=count,
                    threshold_status=status,
                    share_denominator="D5.scored_base_rub",
                )
                self._add("D5", line, "group_amount_rub", amount, entity, unit="money", currency="RUB")
                self._add("D5", line, "group_share_pct", share, entity, unit="percent")
                self._add("D5", line, "group_threshold_status", status, entity)
                self._add("D5", line, "group_scored_positions", count, entity, unit="number")
                if section in {"issuer", "asset_class", "currency"}:
                    self._add("D5", line, "concentration", share, entity, unit="percent")
        for line, (iid, pid, name, value, risk, liquidity, issuer, asset_class, currency, status) in self.rows(
            "D6", "ID"
        ):
            origin = self.positions[iid] if iid.startswith("I") else self.products[iid]
            entity = {
                **origin,
                "scope": "instrument",
                "product_id": pid,
                "name": name,
                "membership_pointer": iid,
                "category": liquidity,
                "asset_class": asset_class,
                "score_status": status,
                "is_free_broker_cash": issuer == "Деньги на брокерских счетах",
            }
            self._add("D6", line, "amount_rub", value, entity, unit="money", currency="RUB")
            fields = (
                "instrument",
                "risk",
                "liquidity",
                "issuer_classification",
                "asset_class_classification",
                "currency_classification",
                "score_status",
            )
            for field, item in zip(fields, (name, risk, liquidity, issuer, asset_class, currency, status), strict=True):
                self._add(
                    "D6",
                    line,
                    field,
                    item,
                    entity,
                    note="Скоринг позиции отсутствует." if status == "Нет оценки" else None,
                )
        for line, (label, value) in self.rows("D8", "Поле"):
            if "`" in label:
                self._add(
                    "D8",
                    line,
                    label.split("`")[1],
                    value,
                    portfolio,
                    unit="percent",
                    note="Прогноз и целевой ориентир отделены от исторической доходности.",
                    basis={"scope": "whole_portfolio", "rate_basis": "annual"}
                    if "годовая доходность портфеля" in label.casefold() else None,
                )

    def _load_benchmarks(self) -> None:
        last = date.fromisoformat(self.as_of)
        for line, (code, name, kind, *cells) in self.rows("D7", "Код"):
            entity = _entity("benchmark", code, name, benchmark_metric_type=kind)
            for month, value in enumerate(cells[:-1], 1):
                day = min(date(last.year, month, calendar.monthrange(last.year, month)[1]), last).isoformat()
                for field in ("monthly_change_pct", "market_benchmarks"):
                    note = (
                        "Месячное изменение восстановлено из накопленных значений IMOEX, переданных для таблицы."
                        if code == "IMOEX" and month in IMOEX_RECONSTRUCTED_MONTHS
                        else None
                    )
                    self._add(
                        "D7",
                        line,
                        field,
                        value,
                        entity,
                        day=day,
                        period="month",
                        unit="percent",
                        method=code,
                        note=note,
                    )
            for field in ("ytd_change_pct", "market_benchmarks"):
                self._add("D7", line, field, cells[-1], entity, period="ytd", unit="percent", method=code)

    def _validate_keys(self) -> None:
        for dataset, rows in self.records.items():
            keys = [(row["entity"]["id"], row["field"], row["as_of"], row["period"]) for row in rows]
            if len(keys) != len(set(keys)):
                message = f"Duplicate evidence in {dataset}"
                raise ValueError(message)
        values = {
            row["entity"]["id"]: row["value"]
            for key in ("D1", "D2")
            for row in self.records[key]
            if row["field"] in {"cost", "current_value"}
        }
        for row in self.records["D6"]:
            if row["field"] == "amount_rub" and Decimal(row["value"]) != Decimal(values[row["entity"]["id"]]):
                message = f"D6 value differs from D1/D2: {row['source_pointer']}"
                raise ValueError(message)
