"""Section-level schema discovery for the staged fin-data experiment."""

from pydantic import TypeAdapter

from jq_agent.portfolio_models import PortfolioSnapshot
from jq_agent.reader import DATA_SCHEMA, DATASETS, PortfolioReader

CATALOG = {
    key: definition.get("title", "Синтетический справочник рыночных инструментов")
    for key, definition in DATA_SCHEMA["properties"].items()
}
DESCRIBE_QUERY = {
    "type": "object",
    "additionalProperties": False,
    "required": ["describe"],
    "properties": {"describe": {"enum": DATASETS}},
}


def describe(reader: PortfolioReader, dataset: str) -> dict:
    annotation = PortfolioSnapshot.model_fields[dataset].annotation
    section = {"schema": TypeAdapter(annotation).json_schema()}
    if dataset == "D9":
        section["guide"] = "where задаётся относительно одной записи instruments[], например ticker."
        return section

    combinations: dict[str, dict[str, set[str | None]]] = {}
    for row in reader.document[dataset]:
        levels = combinations.setdefault(row["field"], {})
        levels.setdefault(row["entity"]["scope"], set()).add(row["period"])
    section["observed_field_scope_period"] = {
        field: {scope: sorted(periods, key=lambda p: p or "") for scope, periods in levels.items()}
        for field, levels in combinations.items()
    }
    return section
