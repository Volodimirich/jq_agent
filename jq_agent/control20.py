"""Run the twenty reference selections on a local portfolio snapshot."""

import argparse
import json
from datetime import date
from pathlib import Path

from .reader import PAGE_SIZE, PortfolioReader


BASKET = json.loads(Path(__file__).with_suffix(".json").read_bytes())


def read_selection(reader, definition, as_of):
    dataset = definition["dataset"]
    filters = definition["filters"]
    where = [{"path": key, "op": "eq", "value": val} for key, val in filters.items()]
    if dataset == "D9":
        if reader.market_metadata["as_of"] != as_of:
            return {"pages": [], "records": [], "issue": "D9 snapshot date differs"}
    elif filters.get("period") == "month":
        where.extend([
            {"path": "start", "op": "ge", "value": as_of[:4] + "-01-01"},
            {"path": "end", "op": "le", "value": as_of},
        ])
    else:
        where.append({"path": "as_of", "op": "eq", "value": as_of})

    pages = []
    records = []
    offset = 0
    while offset is not None:
        request = {"dataset": dataset, "where": where, "offset": offset, "limit": PAGE_SIZE}
        page = reader.query(request)
        pages.append(request)
        records.extend(page["records"])
        offset = page["next_offset"]
    return {"pages": pages, "records": records}


def run(reader, as_of):
    selections = {name: read_selection(reader, definition, as_of)
                  for name, definition in BASKET["selections"].items()}
    cases = []
    for case in BASKET["questions"]:
        missing = [name for name in case["reads"] if not selections[name]["records"]]
        cases.append({**case, "missing_selections": missing})
    return {"as_of": as_of, "questions": cases, "selections": selections}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    report = run(PortfolioReader(args.snapshot), args.as_of.isoformat())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(int(any(case["missing_selections"] for case in report["questions"])))
