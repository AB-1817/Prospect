from __future__ import annotations

import os
from datetime import timedelta
from decimal import Decimal

# Tests answer for the code as it ships, never for the machine running them.
# The research subsystem's settings fall back to `.env` when the process
# environment is silent, so without this a developer with RAG_ENABLED=true in
# their own `.env` would see the tests that assert the flag is off by default
# fail, and someone would eventually "fix" them by deleting the assertion.
# Set before anything imports a config, which is why it is at module level.
os.environ.setdefault("PROSPECT_IGNORE_DOTENV", "1")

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
    AuthSession,
    ExtractedField,
    Run,
    RunDocument,
    User,
    VerificationStatus,
    utcnow,
)
from backend.services import auth


#: Modules that read the supplied case documents rather than fixtures. That
#: is deliberate -- it is what makes them catch what they catch -- but the
#: package is not ours to redistribute, so on a machine without it these
#: skip with a reason instead of failing with a missing file.
NEEDS_SOURCES = (
    "test_annotations.py", "test_locator.py", "test_ocr.py", "test_pdf_parser.py",
    "test_pipeline.py", "test_router.py", "test_verifier.py",
)


def have_sources() -> bool:
    from backend.config import settings

    return any(settings.sources_dir.rglob("*.pdf"))


def pytest_collection_modifyitems(config, items):
    if have_sources():
        return
    from backend.config import settings

    skip = pytest.mark.skip(
        reason=f"the supplied case documents are not in {settings.sources_dir}; "
               f"place the package there to run the tests that read the real PDFs")
    for item in items:
        if item.path.name in NEEDS_SOURCES:
            item.add_marker(skip)


@pytest.fixture
def sources():
    """Skip a single test that needs the supplied documents."""
    if not have_sources():
        pytest.skip("the supplied case documents are not on this machine")


def can_read_a_scan() -> bool:
    """Whether a scanned page can be turned into text on this machine.

    Two of the gold set's witnesses are read off scans of newspaper pages, so
    they need either an OCR engine or the cache of what one already produced.
    The cache lives in storage/, which is not in the repository, so on a fresh
    clone without Tesseract installed those witnesses cannot be read at all.

    That is not a defect in the gate -- the gate refuses them correctly, with
    "quoted text is not on page 1" -- and a test that fails for that reason
    teaches people to ignore failures.
    """
    from backend.config import settings
    from backend.services.parser.ocr import available_engines

    if available_engines():
        return True
    cache = settings.storage_dir / "ocr"
    return cache.exists() and any(cache.iterdir())


@pytest.fixture
def reads_scans():
    if not can_read_a_scan():
        pytest.skip("no OCR engine is installed and storage/ocr holds no "
                    "cached text, so a scanned page cannot be read here. "
                    "Install Tesseract to run this.")


@pytest.fixture
def exposure_deck():
    """Skip a test that needs the capital market exposure summary.

    That one document is deliberately not in the repository: it is the bank's
    own position rather than anything about the issuer, so it is the one file
    whose absence costs the case nothing. A test that reads it therefore has
    to skip on a clone rather than fail, and has to say which file it wanted
    -- a test failing for a reason that is not a defect teaches people to
    ignore failures.
    """
    from backend.config import settings

    path = (settings.sources_dir / "03_Redacted_Internal_Data"
            / "Capital Market Exposure as on Sep 2026.pptx")
    if not path.exists():
        pytest.skip(f"{path.name} is not in the repository by design; place "
                    f"it in {path.parent} to run this test")
    return path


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
    "net_worth_fy26": ("Net worth, FY2026", "5,531.59", Decimal("553.159"),
                       "INR_CRORE", "FY2026", 428, "Net Worth (I) 5,531.59"),
    "diluted_eps_fy26": ("Diluted EPS, FY2026", "8.88", Decimal("8.88"),
                         "INR", "FY2026", 138, "Diluted EPS 8.88"),
    "nav_per_share_fy26": ("Net asset value per share, FY2026", "96.57",
                           Decimal("96.57"), "INR", "FY2026", 428,
                           "Net asset value per Equity Share 96.57"),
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
    for d in docs.values():
        db.add(RunDocument(run_id=RUN, document_id=d.id, added_by="fixture"))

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


# ------------------------------------------------------------------ the app

@pytest.fixture
def people(db):
    """One signed-in person per role, as request headers."""
    out = {}
    for role in auth.ROLES:
        user = User(username=role, display_name=f"{role.capitalize()} Person",
                    role=role, password_hash="not-a-usable-hash")
        db.add(user)
        db.flush()
        token = f"token-{role}"
        db.add(AuthSession(token_hash=auth._digest(token), user_id=user.id,
                           expires_at=utcnow() + timedelta(hours=1)))
        out[role] = {"Authorization": f"Bearer {token}"}
    db.commit()
    return out


@pytest.fixture
def api(tonbo_full, monkeypatch, tmp_path):
    """The app, talking to the seeded in-memory database."""
    from fastapi.testclient import TestClient

    from backend import main
    from backend.db import get_db
    from backend.services.output import paths

    def output_dir(run_id):
        d = tmp_path / "outputs" / run_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(main, "upgrade", lambda engine: [])
    monkeypatch.setattr(paths, "output_dir", output_dir)
    tonbo_full.add(Run(run_id=RUN, issuer="Tonbo Imaging India Limited",
                       stage="extraction"))
    tonbo_full.commit()
    main.app.dependency_overrides[get_db] = lambda: tonbo_full
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()
