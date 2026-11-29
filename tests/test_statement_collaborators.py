from datetime import datetime as DateTime

from medclaim.billing import statement
from medclaim.models import Contract


class _PaymentResult:
    def __init__(self, paid):
        self.paid = paid

    def fetchone(self):
        return {"paid": self.paid}


class _PaymentConnection:
    def __init__(self, payments):
        self.payments = payments

    def execute(self, query, parameters):
        claim_id, = parameters
        return _PaymentResult(self.payments.get(claim_id, 0))


def test_aggregate_charges_totals_payments_and_newest_date():
    connection = _PaymentConnection({"C-001": 3_001})
    claim_rows = [
        {
            "id": "C-001",
            "service_date": "2023-12-28",
            "amount_cents": 10_001,
            "adjustment_cents": None,
            "status": None,
        },
        {
            "id": "C-002",
            "service_date": "2024-01-03",
            "amount_cents": 5_000,
            "adjustment_cents": 250,
            "status": "processed",
        },
    ]

    aggregate = statement._aggregate_charges(connection, claim_rows)

    assert aggregate.total_charges == 15_001
    assert aggregate.total_adjustments == 250
    assert aggregate.total_payments == 3_001
    assert aggregate.newest_service_date == "2024-01-03"
    assert aggregate.working == [
        {
            "id": "C-001",
            "service_date": "2023-12-28",
            "month": "2023-12",
            "charge": 10_001,
            "adjustment": 0,
            "paid": 3_001,
            "status": None,
        },
        {
            "id": "C-002",
            "service_date": "2024-01-03",
            "month": "2024-01",
            "charge": 5_000,
            "adjustment": 250,
            "paid": 0,
            "status": "processed",
        },
    ]


def test_resolve_statement_contract_uses_newest_service_date(mocker):
    contract = Contract(rate_pct=70, effective_date="2024-01-01")
    resolver = mocker.patch(
        "medclaim.billing.statement.resolve_contract",
        return_value=contract,
    )

    as_of, actual_contract, allowed_rate = statement._resolve_statement_contract(
        "BCBS-001", "2023-12-28"
    )

    assert (as_of, actual_contract, allowed_rate) == (
        "2023-12-28", contract, 70
    )
    resolver.assert_called_once_with("BCBS-001", "2023-12-28")


def test_resolve_statement_contract_uses_current_date_when_no_claims(mocker):
    class FixedDateTime:
        @classmethod
        def utcnow(cls):
            return DateTime(2026, 11, 29)

    mocker.patch.object(statement, "datetime", FixedDateTime)
    resolver = mocker.patch(
        "medclaim.billing.statement.resolve_contract",
        return_value=None,
    )

    as_of, contract, allowed_rate = statement._resolve_statement_contract(
        "AETNA-002", None
    )

    assert (as_of, contract, allowed_rate) == ("2026-11-29", None, 0)
    resolver.assert_called_once_with("AETNA-002", "2026-11-29")


def test_render_statement_preserves_estimates_and_money_formatting(mocker):
    class FixedDateTime(DateTime):
        @classmethod
        def utcnow(cls):
            return cls(2026, 11, 29)

    mocker.patch.object(statement, "datetime", FixedDateTime)
    aggregate = statement._ChargeAggregate(
        working=[
            {
                "id": "C-001",
                "service_date": "2099-01-02",
                "month": "2099-01",
                "charge": 12_500,
                "adjustment": 500,
                "paid": 0,
                "status": "submitted",
            },
            {
                "id": "C-002",
                "service_date": "2099-02-02",
                "month": "2099-02",
                "charge": 20_000,
                "adjustment": 0,
                "paid": 12_500,
                "status": "approved",
            },
        ],
        total_charges=32_500,
        total_adjustments=500,
        total_payments=12_500,
        newest_service_date="2099-02-02",
    )
    contract = Contract(rate_pct=80, effective_date="2099-01-01")

    rendering = statement._render_statement(
        "P-2001", "BCBS-001", aggregate, contract, "2099-02-02", 80
    )

    lines = rendering.statement_text.splitlines()
    assert [(line.claim_id, line.charge_cents) for line in rendering.lines] == [
        ("C-001", 12_500),
        ("C-002", 20_000),
    ]
    assert rendering.balance == 19_500
    assert "Contract as of 2099-02-02: 80% allowed" in lines
    assert any(line.startswith("  C-001") and line.endswith("12500") for line in lines)
    assert any("you may owe (est)" in line and line.endswith("2000") for line in lines)
    assert any("C-002" in line and "[approved]" in line for line in lines)
    assert any(line.startswith("Balance due") and line.endswith("19500") for line in lines)
    assert any("C-002" in line and "(62% of charge)" in line for line in lines)
