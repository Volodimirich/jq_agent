"""Read-only, paginated jq selections over the typed source snapshot."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import date
from functools import cached_property
from pathlib import Path

from jsonschema import Draft202012Validator

DATA_SCHEMA = json.loads(Path(__file__).with_name("portfolio.schema.json").read_bytes())
VALIDATOR = Draft202012Validator(DATA_SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER)
DATASETS = list(DATA_SCHEMA["properties"])
PAGE_SIZE = 50
QUERY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "description": "read_portfolio: условия where объединяются через И. Пути относительно строки. eq — точное сравнение, ge/le — границы дат ISO. Для продолжения используй next_offset предыдущей страницы.",
    "required": ["dataset", "where", "offset", "limit"],
    "properties": {
        "dataset": {"enum": DATASETS},
        "where": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["path", "op", "value"],
                "properties": {
                    "path": {"type": "string"},
                    "op": {"enum": ["eq", "ge", "le"]},
                    "value": {"type": ["string", "number", "boolean", "null"]},
                },
            },
        },
        "offset": {"type": "integer", "minimum": 0, "maximum": 1000000},
        "limit": {"type": "integer", "minimum": 1, "maximum": PAGE_SIZE},
    },
}
REQUEST_VALIDATOR = Draft202012Validator(QUERY_SCHEMA)
# The program is constant. Model-provided paths and literals are data, never jq code.


def _validate_filters(dataset: str, conditions: list[dict]) -> None:
    definitions = DATA_SCHEMA["$defs"]
    allowed = set(definitions["instrument" if dataset == "D9" else "observation"]["properties"])
    if dataset != "D9":
        allowed.discard("entity")
        allowed.update("entity." + k for k in definitions["entity"]["properties"])
    for condition in conditions:
        path = condition["path"]
        if path not in allowed:
            msg = f"{dataset}: unknown filter path {path!r}. Available row paths: {', '.join(sorted(allowed))}"
            raise ValueError(msg)
        if condition["op"] in ("ge", "le"):
            if path not in {"as_of", "start", "end", "maturity_date"}:
                msg = "Range filters require a date field"
                raise ValueError(msg)
            value = condition["value"]
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                msg = "Use ISO dates YYYY-MM-DD"
                raise ValueError(msg)
        if path == "field":
            fields = DATA_SCHEMA["properties"][dataset]["items"]["allOf"][1]["properties"]["field"]["enum"]
            if condition["value"] not in fields:
                msg = f"{dataset}: unknown metric {condition['value']!r}"
                raise ValueError(msg)


class PortfolioReader:
    def __init__(self, path: Path) -> None:
        self.document = json.loads(path.read_bytes())
        VALIDATOR.validate(self.document)
        self.market_metadata = {k: v for k, v in self.document["D9"].items() if k != "instruments"}

    @cached_property
    def snapshot(self) -> dict:
        """Observed query paths, types and metric names, once per loaded portfolio."""
        executable = shutil.which("jq")
        if executable is None:
            msg = "Building the portfolio snapshot requires jq on PATH"
            raise FileNotFoundError(msg)
        result = subprocess.run(  # noqa: S603 -- static local jq program.
            [executable, "-cf", str(Path(__file__).with_name("snapshot.jq"))],
            input=json.dumps(self.document),
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        snapshot = json.loads(result.stdout)
        for dataset, entry in snapshot["datasets"].items():
            definition = DATA_SCHEMA["properties"][dataset]
            entry["description"] = definition["title"] + ". " + definition["description"]
        snapshot["row_guide"] = (
            "D1–D8: field — показатель, value — строка, entity.scope — уровень объекта. "
            "Периоды month и ytd означают месяц и итог с начала года. "
            "D1: общий итог имеет entity.scope=portfolio, итоги групп и продуктов вложены. "
            "D9: фильтры относительно инструмента, например ticker. Метаданные приходят в source."
        )
        return snapshot

    def query(self, request: dict) -> dict:
        REQUEST_VALIDATOR.validate(request)
        dataset = request["dataset"]
        market = dataset == "D9"
        rows = self.document[dataset]["instruments"] if market else self.document[dataset]
        _validate_filters(dataset, request["where"])
        executable = shutil.which("jq")
        if executable is None:
            msg = "Reading portfolio data requires jq on PATH"
            raise FileNotFoundError(msg)
        result = subprocess.run(  # noqa: S603 -- static program, inputs passed as JSON data.
            [executable, "-c", "--argjson", "q", json.dumps(request), "-f", str(Path(__file__).with_name("select.jq"))],
            input=json.dumps(rows),
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        selected = json.loads(result.stdout)
        records = []
        for item in selected["page"]:
            row = item["value"]
            pointer = f"/instruments/{item['key']}" if market else row["source_pointer"]
            records.append({"pointer": pointer, "row": row})
        end = request["offset"] + len(records)
        return {
            "query": request,
            "total_matches": selected["total"],
            "records": records,
            "next_offset": end if end < selected["total"] else None,
            **({"source": self.market_metadata} if market else {}),
        }
