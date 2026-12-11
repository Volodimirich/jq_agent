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


def replay(reader, report, directory):
    """Replay only the pages actually requested, then compare their rows to the reference."""
    for case in report["questions"]:
        trace = json.loads((directory / f"q{case['id']:02d}.json").read_text(encoding="utf-8-sig"))
        if (trace["id"], trace["question"]) != (case["id"], case["question"]):
            raise ValueError(f"Trace does not match question {case['id']}")
        seen = set()
        for call in trace["calls"]:
            query = call["query"]
            page = reader.query(query)
            seen.update((query["dataset"], item["pointer"]) for item in page["records"])

        gaps = []
        matched = 0
        for name in case["reads"]:
            selection = report["selections"][name]
            dataset = BASKET["selections"][name]["dataset"]
            missing = []
            for item in selection["records"]:
                if (dataset, item["pointer"]) in seen:
                    matched += 1
                else:
                    missing.append(item["pointer"])
            if missing:
                gaps.append({"selection": name, "missing_pointers": missing})

        if case["missing_selections"]:
            status = "REFERENCE_INCOMPLETE"
        elif not gaps:
            status = "FULL"
        elif matched:
            status = "PARTIAL"
        else:
            status = "MISSED"
        case["replay"] = {"status": status, "calls": len(trace["calls"]),
                          "matched_rows": matched, "gaps": gaps}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--replay", type=Path, help="Directory with q01.json ... q20.json model traces")
    args = parser.parse_args()
    reader = PortfolioReader(args.snapshot)
    report = run(reader, args.as_of.isoformat())
    if args.replay:
        replay(reader, report, args.replay)
    report["mode"] = "replay" if args.replay else "reference"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    incomplete = any(case["missing_selections"] or
                     (args.replay and case["replay"]["status"] != "FULL") for case in report["questions"])
    raise SystemExit(int(incomplete))
