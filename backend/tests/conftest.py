from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401  - registers the tables
from backend.db import Base
from backend.models.core import (
    Confidentiality,
    Document,
    DocumentType,
    ExtractedField,
    VerificationStatus,
)


@pytest.fixture
def db():
    """A fresh in-memory database per test.

    StaticPool, not the default. An in-memory SQLite database lives inside
    one connection, and the default SingletonThreadPool hands each thread a
    connection of its own -- so a request served on the test client's worker
    thread would open a second, empty database and report that none of the
    tables exist. StaticPool shares the single connection across threads.
    """
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


RUN = "run-tonbo-test"

#: Figures taken from the supplied Tonbo documents, with the page each was
#: read from. These are the real values; the tests below are therefore a
#: check against the case, not against invented data.
#:
#: key -> (label, raw, canonical value, canonical unit, period, page, quote)
TONBO_FACTS: dict[str, tuple] = {
    "issuer_name": ("Issuer name", "Tonbo Imaging India Limited", None, None,
                    None, 1, "TONBO IMAGING INDIA LIMITED"),
    "fresh_issue_shares": ("Fresh issue shares", "0", Decimal(0), "SHARES",
                           None, 106, "there is no fresh issue"),
    "offer_for_sale_shares": ("Offer for sale shares", "12,174,046",
                              Decimal("12174046"), "SHARES", None, 106,
                              "Offer for Sale of 12,174,046 Equity Shares"),
    "price_band_lower": ("Price band, floor", "665", Decimal("665"), "INR",
                         None, 138, "Price Band: Rs. 665"),
    "price_band_upper": ("Price band, cap", "700", Decimal("700"), "INR",
                         None, 138, "to Rs. 700 per Equity Share"),
    "face_value": ("Face value", "2", Decimal("2"), "INR", None, 1,
                   "face value of Rs. 2 each"),
    "lot_size": ("Lot size", "21", Decimal("21"), "SHARES", None, 1,
                 "Bid Lot: 21 Equity Shares"),
    "pre_issue_shares": ("Pre-issue equity shares", "57,282,100",
                         Decimal("57282100"), "SHARES", None, 106,
                         "57,282,100 Equity Shares"),
    "post_issue_shares": ("Post-issue equity shares", "57,282,100",
                          Decimal("57282100"), "SHARES", None, 106,
                          "57,282,100 Equity Shares"),
    "promoter_holding_pre": ("Promoter holding, pre-issue", "18.58",
                             Decimal("18.58"), "PERCENT", None, 106, "18.58%"),
    "promoter_holding_post": ("Promoter holding, post-issue", "14.56",
                              Decimal("14.56"), "PERCENT", None, 106, "14.56%"),
    "employee_reservation_shares": ("Employee reservation", "14,000",
                                    Decimal("14000"), "SHARES", None, 1,
                                    "Employee Reservation Portion of 14,000"),
    "employee_discount": ("Employee discount", "65", Decimal("65"), "INR",
                          None, 1, "a discount of Rs. 65 per Equity Share"),
    "pat_fy26": ("Profit after tax, FY2026", "508.80", Decimal("50.880"),
                 "INR_CRORE", "FY2026", 329, "Profit for the year 508.80"),
    "pat_fy25": ("Profit after tax, FY2025", "727.57", Decimal("72.757"),
                 "INR_CRORE", "FY2025", 329, "Profit for the year 727.57"),
    "pat_fy24": ("Profit after tax, FY2024", "685.43", Decimal("68.543"),
                 "INR_CRORE", "FY2024", 329, "Profit for the year 685.43"),
    "pat_q1fy27": ("Profit after tax, Q1 FY2027", "(177.37)",
                   Decimal("-17.737"), "INR_CRORE", "Q1FY2027", 329,
                   "Profit for the period (177.37)"),
    "net_worth_fy26": ("Net worth, FY2026", "6,108.40", Decimal("610.840"),
                       "INR_CRORE", "FY2026", 335, "Total equity 6,108.40"),
    "diluted_eps_fy26": ("Diluted EPS, FY2026", "8.88", Decimal("8.88"),
                         "INR", "FY2026", 138, "Diluted EPS 8.88"),
    "nav_per_share_fy26": ("Net asset value per share, FY2026", "106.64",
                           Decimal("106.64"), "INR", "FY2026", 138,
                           "Net asset value per Equity Share 106.64"),
    "anchor_total_shares": ("Anchor allocation, shares", "3,648,013",
                            Decimal("3648013"), "SHARES", None, 1,
                            "3,648,013 Equity Shares to Anchor Investors"),
    "anchor_price": ("Anchor allocation price", "700", Decimal("700"), "INR",
                     None, 1, "at an Anchor Investor Offer Price of Rs. 700"),
    "credit_rating": ("Credit rating", "CRISIL BBB+/Stable (Assigned)", None,
                      None, None, 1, "CRISIL BBB+/Stable (Assigned)"),
}

#: Which document each field was read from, by catalogue source.
_DOC_FOR = {
    "anchor_total_shares": "anchor", "anchor_price": "anchor",
    "credit_rating": "rating",
}


@pytest.fixture
def tonbo(db):
    """A run seeded with verified Tonbo readings, as the gate would leave them."""
    docs = {
        "rhp": Document(
            doc_id="RHP-001", file_name="Tonbo imaging India limited RHP.pdf",
            stored_path="storage/documents/aa/rhp.pdf", doc_type=DocumentType.RHP,
            confidentiality=Confidentiality.PUBLIC, checksum_sha256="a" * 64,
            page_count=554),
        "anchor": Document(
            doc_id="ANCHOR-001", file_name="Anchor Intimation Letter.pdf",
            stored_path="storage/documents/bb/anchor.pdf",
            doc_type=DocumentType.ANCHOR, confidentiality=Confidentiality.PUBLIC,
            checksum_sha256="b" * 64, page_count=7),
        "rating": Document(
            doc_id="RATING-001", file_name="Rating Rationale.pdf",
            stored_path="storage/documents/cc/rating.pdf",
            doc_type=DocumentType.RATING,
            confidentiality=Confidentiality.PUBLIC, checksum_sha256="c" * 64,
            page_count=8),
    }
    for d in docs.values():
        db.add(d)
    db.flush()

    for key, (label, raw, value, unit, period, page, quote) in TONBO_FACTS.items():
        doc = docs[_DOC_FOR.get(key, "rhp")]
        db.add(ExtractedField(
            run_id=RUN, field_key=key, label=label, group="seed",
            raw_value=raw,
            value_num=float(value) if value is not None else None,
            unit=unit, period=period,
            canonical_text=str(value) if value is not None else None,
            canonical_value=float(value) if value is not None else None,
            canonical_unit=unit,
            document_id=doc.id, page=page, quote=quote,
            bbox={"x0": 70.0, "y0": 300.0, "x1": 320.0, "y1": 312.0},
            model_confidence=0.95, status=VerificationStatus.VERIFIED,
            gate_report={"passed": True}, model_name="seed",
        ))
    db.commit()
    return db


#: NOT READ FROM ANY DOCUMENT.
#:
#: The supplied package does not give us a verified revenue line, so these
#: three figures are placeholders, present only to exercise the margin,
#: growth and CAGR code paths. They are kept in a separate dictionary, under
#: this notice, so that no one mistakes them for readings. Nothing in the
#: default fixture uses them.
SYNTHETIC_REVENUE: dict[str, tuple] = {
    "revenue_fy26": ("Revenue from operations, FY2026", "2,977.26",
                     Decimal("297.726"), "INR_CRORE", "FY2026", 329,
                     "Revenue from operations 2,977.26"),
    "revenue_fy25": ("Revenue from operations, FY2025", "2,316.42",
                     Decimal("231.642"), "INR_CRORE", "FY2025", 329,
                     "Revenue from operations 2,316.42"),
    "revenue_fy24": ("Revenue from operations, FY2024", "1,826.10",
                     Decimal("182.610"), "INR_CRORE", "FY2024", 329,
                     "Revenue from operations 1,826.10"),
}


def add_fields(db, mapping: dict[str, tuple], doc_type=DocumentType.RHP):
    """Insert further verified readings into the seeded run."""
    doc = db.query(Document).filter_by(doc_type=doc_type).first()
    for key, (label, raw, value, unit, period, page, quote) in mapping.items():
        db.add(ExtractedField(
            run_id=RUN, field_key=key, label=label, group="seed", raw_value=raw,
            canonical_text=str(value) if value is not None else None,
            canonical_value=float(value) if value is not None else None,
            canonical_unit=unit, unit=unit, period=period,
            document_id=doc.id, page=page, quote=quote,
            status=VerificationStatus.VERIFIED, model_name="seed"))
    db.commit()
    return db


@pytest.fixture
def tonbo_full(tonbo):
    """The seeded run plus the placeholder revenue lines."""
    return add_fields(tonbo, SYNTHETIC_REVENUE)
