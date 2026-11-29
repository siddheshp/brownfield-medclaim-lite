from medclaim import db
from medclaim.billing.contracts import contract_for_date
from medclaim.billing.statement import build_statement
from medclaim.claims import void_claim, void_claim_legacy


def test_simple_claim_characterization(client, seed):
    seed.claim(
        patient_id="P-2001",
        amount_cents=12_500,
        service_date="2024-06-01",
    )

    stmt = build_statement("P-2001")

    assert len(stmt.lines) == 1
    assert stmt.lines[0].charge_cents == 12_500
    assert stmt.lines[0].is_voided is False
    assert stmt.total_charges_cents == 12_500
    assert stmt.total_adjustments_cents == 0
    assert stmt.balance_cents == 12_500


def test_multiple_claim_categories_characterization(client, seed):
    paid_claim = seed.claim(
        patient_id="P-2001",
        amount_cents=20_000,
        service_date="2024-03-10",
    )
    seed.claim(
        patient_id="P-2001",
        amount_cents=15_000,
        adjustment_cents=1_500,
        service_date="2024-04-12",
    )
    seed.claim(
        patient_id="P-2001",
        amount_cents=10_000,
        service_date="2024-05-20",
    )

    conn = db.connect()
    try:
        conn.execute(
            "insert into remittances "
            "(id, claim_id, paid_cents, posted_date) "
            "values (?, ?, ?, ?)",
            ("R-STATEMENT-MIXED", paid_claim.id, 12_000, "2024-06-01"),
        )
        conn.commit()
    finally:
        conn.close()

    stmt = build_statement("P-2001")

    assert len(stmt.lines) == 3
    assert stmt.total_charges_cents == 45_000
    assert stmt.total_adjustments_cents == 1_500
    assert stmt.balance_cents == 31_500
    assert "Service month 2024-03" in stmt.rendered_text
    assert "Service month 2024-04" in stmt.rendered_text
    assert "Service month 2024-05" in stmt.rendered_text
    assert "payer paid" in stmt.rendered_text
    assert "you may owe (est)" in stmt.rendered_text


def test_adjusted_claim_characterization(client, seed):
    seed.claim(
        patient_id="P-2001",
        amount_cents=10_000,
        adjustment_cents=800,
        service_date="2024-06-01",
    )

    stmt = build_statement("P-2001")

    assert stmt.total_charges_cents == 10_000
    assert stmt.total_adjustments_cents == 800
    assert stmt.balance_cents == 9_200
    assert "adjustment        -" in stmt.rendered_text
    assert "you may owe (est)" in stmt.rendered_text


def test_modern_voided_claim_characterization(client, seed):
    claim = seed.claim(
        patient_id="P-2001",
        amount_cents=11_000,
        service_date="2024-06-01",
    )
    void_claim(claim.id, reason="duplicate")

    stmt = build_statement("P-2001")

    assert claim.id not in [line.claim_id for line in stmt.lines]
    assert stmt.total_charges_cents == 0
    assert stmt.total_adjustments_cents == 0
    assert stmt.balance_cents == 0


def test_legacy_voided_claim_remains_characterized(client, seed):
    claim = seed.claim(
        patient_id="P-2001",
        amount_cents=11_000,
        service_date="2024-06-01",
    )
    void_claim_legacy(claim.id, reason="old correction")

    stmt = build_statement("P-2001")

    assert claim.id in [line.claim_id for line in stmt.lines]
    assert stmt.total_charges_cents == 11_000
    assert stmt.balance_cents == 11_000


def test_contract_boundary_claim_characterization(client):
    stmt = build_statement("P-1077")

    assert contract_for_date("BCBS-001", "2023-12-28").rate_pct == 80
    assert stmt.total_charges_cents == 40_000
    assert stmt.total_adjustments_cents == 0
    assert stmt.balance_cents == 40_000
    assert "Contract as of 2023-12-28: 70% allowed" in stmt.rendered_text
    assert "you may owe (est)     12000" in stmt.rendered_text
