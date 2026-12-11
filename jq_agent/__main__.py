"""Local conversion, schema discovery and paginated jq reads."""

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from jsonschema import ValidationError

from .discovery import CATALOG, describe
from .reader import DATASETS, VALIDATOR, PortfolioReader
from .table_portfolio import TablePortfolio


def convert(table: Path, market: Path, output: Path) -> None:
    if output.resolve() in (table.resolve(), market.resolve()):
        raise ValueError("Choose an output path distinct from both inputs")
    document = {**TablePortfolio(table).records, "D9": json.loads(market.read_bytes())}
    VALIDATOR.validate(document)
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False, mode="w", encoding="utf-8") as temp:
        path = Path(temp.name)
        try:
            json.dump(document, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
            temp.close()
            os.replace(path, output)
        finally:
            path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("convert", help="Convert the curated Markdown and market JSON to a snapshot")
    command.add_argument("table", type=Path)
    command.add_argument("market", type=Path)
    command.add_argument("output", type=Path)
    commands.add_parser("catalog", help="List dataset titles")
    command = commands.add_parser("describe", help="Open the schema and observed combinations of one dataset")
    command.add_argument("snapshot", type=Path)
    command.add_argument("dataset", choices=DATASETS)
    command = commands.add_parser("query", help="Read one page from a snapshot using a JSON filter")
    command.add_argument("snapshot", type=Path)
    command.add_argument("request")
    command = commands.add_parser("structure", help="Show observed fields, paths and types")
    command.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "convert":
            convert(args.table, args.market, args.output)
            return
        if args.command == "catalog":
            result = CATALOG
        else:
            reader = PortfolioReader(args.snapshot)
            if args.command == "describe":
                result = describe(reader, args.dataset)
            elif args.command == "structure":
                result = reader.snapshot
            else:
                result = reader.query(json.loads(args.request))
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except ValidationError as error:
        parser.exit(2, f"Invalid {error.json_path}: {error.message}\n")
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
