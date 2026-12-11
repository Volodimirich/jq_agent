"""Слепок портфеля D1–D9 в Pydantic 2.12. Начните чтение с PortfolioSnapshot.

Источник — jq_agent/portfolio.schema.json. Проверка JSON:
PortfolioSnapshot.model_validate_json(payload). MISSING означает, что ключ можно опустить.
"""

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.experimental.missing_sentinel import MISSING


class SnapshotModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Entity(SnapshotModel):
    """Объект наблюдения. Дополнительные ключи зависят от разреза данных."""
    scope: str
    id: str
    # Код объекта в данном разрезе. У биржевого инструмента может содержать тикер.
    code: str
    name: str
    position_id: str | MISSING = MISSING
    isin: str | MISSING = MISSING
    section: str | MISSING = MISSING
    share_denominator: str | MISSING = MISSING
    asset_class: str | MISSING = MISSING
    original_source: str | MISSING = MISSING
    # Идентификатор продукта, к которому источник привязал эту запись.
    product_id: str | MISSING = MISSING
    threshold_status: str | MISSING = MISSING
    scored_positions: str | MISSING = MISSING
    benchmark_metric_type: str | MISSING = MISSING
    product_type: str | MISSING = MISSING
    category: str | MISSING = MISSING
    account: str | MISSING = MISSING
    score_status: str | MISSING = MISSING
    membership_pointer: str | MISSING = MISSING
    aliases: list[str] | MISSING = MISSING
    child_positions: int | MISSING = MISSING
    is_cash_account: bool | MISSING = MISSING
    is_free_broker_cash: bool | MISSING = MISSING


class Observation(SnapshotModel):
    """Одна строка D1–D8 — один показатель объекта на дату или за период."""

    source: str
    filename: str
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    adapter_version: str
    retrieved_at: AwareDatetime
    # Ключ показателя. Допустимые значения перечислены в классах D1–D8.
    field: str
    # Исходное нормализованное значение. Decimal хранится строкой, без округления.
    value: str
    value_type: Literal["decimal", "text"]
    unit: str | None
    currency: str | None
    entity: Entity
    as_of: date
    # null — срез, month — месяц, ytd — накопленный период.
    period: Literal["month", "ytd"] | None
    start: date | None
    end: date | None
    method: str | None
    source_pointer: str
    limitations: list[str]
    transform: str
    scope: str | MISSING = MISSING
    rate_basis: str | MISSING = MISSING


class D1Observation(Observation):
    """Портфель и продукты до продукта/счёта.

    На дату среза cost хранит стоимость в рублях, amount — сумму в валюте продукта.
    В текущем снимке cost встречается на трёх уровнях entity.scope:
    portfolio — итог портфеля, product_type — итог группы, product — продукт.
    При сложении строк разных уровней одни и те же активы можно учесть дважды.
    Карты и пенсионные продукты включены в общий баланс.
    """

    field: Literal[
        "amount",  # Сумма
        "child_positions",
        "cost",  # Стоимость
        "currency",  # Валюта
        "included_in_returns",
        "included_in_total",
        "name",  # Название
        "product_type",  # Тип продукта
    ]


class D2Observation(Observation):
    """Позиции: инструменты и эмитенты.

    Позиции Т‑0 с привязкой к счёту и стабильному position_id; нулевые позиции сохранены.
    """

    field: Literal[
        "account_amount_rub",
        "current_value",  # Текущая стоимость
        "instrument",  # Инструмент
        "positions_minus_account_rub",
        "positions_total_rub",
        "quantity",  # Количество
        "score_status",
    ]


class D3Observation(Observation):
    """Доходность и результат по портфелю, классу активов, продуктам, инструментам.

    Помесячная история и готовые итоги по периодам. Сентябрь заканчивается 20.09. Готовый ytd и
    месяцы — разные записи. Исторические H‑позиции отсутствуют в Т‑0.
    """

    field: Literal[
        "capital_change",  # Изменение стоимости за месяц (delta.amount источника); состав потоков требует сверки
        "contributions",  # Пополнения
        "flow_coverage_months",
        "historical_balance_rub",
        "instrument_aliases",
        "partial_income_rub",
        "payments",  # Выплаты
        "period",  # Период
        "result",  # Результат ₽
        "return_coverage_months",
        "return_expected_months",
        "revaluation",  # Переоценка при наличии
        "twr",  # TWR, доходность %
        "withdrawals",  # Снятия
    ]


class D4Observation(Observation):
    """Инвестпрофиль клиента.

    Оценки скоринга условно относятся к Т‑0 на тестовом стенде. Срок действия профиля не
    подтверждён.
    """

    field: Literal[
        "portfolio_risk",
        "risk_alignment",
        "risk_alignment_implication",
        "risk_alignment_label",
        "risk_profile",  # Риск-профиль клиента
    ]


class D5Observation(Observation):
    """Готовые оценки скоринга клиента/портфеля.

    Оценки скоринга условно относятся к Т‑0 на тестовом стенде. group_share_pct и concentration —
    доли от scored_base_rub, а не от общего портфеля. Разрез группы записан в entity.section.
    """

    field: Literal[
        "concentration",  # Доля группы от базы оценённых позиций, %
        "concentration_threshold_pct",  # Ориентир для разреза концентрации, %
        "diversification",  # Диверсификация
        "group_amount_rub",
        "group_scored_positions",
        "group_share_pct",  # Доля группы от базы оценённых позиций, %
        "group_threshold_status",
        "liquidity",  # Ликвидность
        "risk",  # Риск
        "scored_base_rub",  # База оценённых позиций для долей, ₽
        "scored_positions",
    ]


class D6Observation(Observation):
    """Классификация инструментов клиента.

    Оценки скоринга условно относятся к Т‑0 на тестовом стенде. amount_rub — стоимость Т‑0, не
    сумма вывода. Оценка ликвидности есть только для строк со статусом «Скоринг». Явно отмеченные
    деньги на брокерских счетах записаны отдельно в entity.is_free_broker_cash.
    """

    field: Literal[
        "amount_rub",  # Рублёвая стоимость позиции Т‑0
        "asset_class_classification",
        "currency_classification",
        "instrument",  # Инструмент
        "issuer_classification",
        "liquidity",  # Характеристика ликвидности
        "risk",  # Характеристика риска
        "score_status",
    ]


class D7Observation(Observation):
    """Бенчмаркинг.

    Бенчмарки, курс и инфляция различаются по смыслу. Месячные и YTD значения разделены.
    """

    field: Literal[
        "market_benchmarks",  # Пять рыночных бенчмарков
        "monthly_change_pct",
        "ytd_change_pct",
    ]


class D8Observation(Observation):
    """Прогнозная доходность.

    Годовой прогноз и целевая доходность отделены от исторического TWR. Прогноз не гарантия.
    """

    field: Literal[
        "forecast_return_pct",  # Годовой прогноз доходности, %
        "target_return_pct",  # Целевой ориентир доходности, %
    ]


class MarketInstrument(SnapshotModel):
    """Один инструмент D9. Цена и стоимость лота заданы числами."""

    instrument_id: str
    ticker: str
    instrument: str
    issuer: str
    asset_class: str
    sector: str
    currency: str
    risk: str
    liquidity: str
    price: Annotated[int | float, Field(gt=0)]
    lot_cost: Annotated[int | float, Field(gt=0)]
    lot_size: Annotated[int, Field(ge=1)]
    expected_return_pct: int | float | None
    maturity_date: date | None
    instrument_type: str | None = None
    price_source: str | None = None
    lot_size_source: str | None = None


class SyntheticMarket(SnapshotModel):
    """Дата, горизонт прогноза и определения показателей общие для витрины D9."""

    dataset_id: Literal["D9"]
    dataset_name: str
    source_type: Literal["synthetic"]
    as_of: date
    forecast_horizon_months: Annotated[int, Field(ge=1)]
    expected_return_definition: str
    integration_note: str
    price_definition: str
    lot_size_definition: str
    instruments: list[MarketInstrument]


class PortfolioSnapshot(SnapshotModel):
    """Документ целиком. В D1–D8 лежат наблюдения, в D9 — справочник с метаданными."""

    D1: list[D1Observation]  # Портфель и продукты до продукта/счёта
    D2: list[D2Observation]  # Позиции: инструменты и эмитенты
    D3: list[D3Observation]  # Доходность и результат по портфелю, классу активов, продуктам, инструментам
    D4: list[D4Observation]  # Инвестпрофиль клиента
    D5: list[D5Observation]  # Готовые оценки скоринга клиента/портфеля
    D6: list[D6Observation]  # Классификация инструментов клиента
    D7: list[D7Observation]  # Бенчмаркинг
    D8: list[D8Observation]  # Прогнозная доходность
    D9: SyntheticMarket  # Рыночные характеристики инструментов
