"""Restart during round N must restore the global model produced by round N-1."""

from __future__ import annotations

import os

os.environ.setdefault("ENVIRONMENT", "development")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.api.db.models import Base, Federation, ModelArtifact, Round, RoundStatus
from apps.coordinator.persistence import CoordinatorPersistence


def _persistence(tmp_path, monkeypatch, rounds, artifacts):
    db_url = f"sqlite:///{tmp_path / 'restore.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("FEDERATION_ID", "fed1")
    engine = create_engine(db_url)
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine)
    with session_factory() as db:
        db.add(Federation(id="fed1", name="Fed 1"))
        db.flush()
        for artifact in artifacts:
            db.add(artifact)
        db.flush()
        for rnd in rounds:
            db.add(rnd)
        db.commit()
    p = CoordinatorPersistence()
    p._session = session_factory
    p.federation_id = "fed1"
    return p


def _artifact(round_number: int) -> ModelArtifact:
    return ModelArtifact(
        id=f"global-{round_number}",
        federation_id="fed1",
        round_number=round_number,
        uri=f"memory://global-{round_number}",
        sha256_hash=f"sha256:hash{round_number}",
        model_version=f"sha256:model{round_number}",
    )


def _round(number: int, status: RoundStatus, artifact_id: str | None) -> Round:
    return Round(
        id=f"fed1_round{number}",
        federation_id="fed1",
        round_number=number,
        status=status,
        model_version=f"sha256:model{number}",
        global_model_artifact_id=artifact_id,
    )


def test_restart_while_round_two_collects_restores_round_one_artifact(tmp_path, monkeypatch):
    p = _persistence(
        tmp_path,
        monkeypatch,
        [
            _round(1, RoundStatus.FINALIZED, "global-1"),
            _round(2, RoundStatus.COLLECTING, None),
        ],
        [_artifact(1)],
    )
    restored = p.restore_state()
    assert restored["current_round"] == 2
    assert restored["global_artifact"]["model_version"] == "sha256:model1"
    assert restored["global_artifact"]["uri"] == "memory://global-1"


def test_restart_prefers_the_newest_artifact(tmp_path, monkeypatch):
    p = _persistence(
        tmp_path,
        monkeypatch,
        [
            _round(1, RoundStatus.FINALIZED, "global-1"),
            _round(2, RoundStatus.FINALIZED, "global-2"),
            _round(3, RoundStatus.COLLECTING, None),
        ],
        [_artifact(1), _artifact(2)],
    )
    assert p.restore_state()["global_artifact"]["model_version"] == "sha256:model2"


def test_restart_with_no_artifact_anywhere_returns_none(tmp_path, monkeypatch):
    p = _persistence(tmp_path, monkeypatch, [_round(1, RoundStatus.COLLECTING, None)], [])
    assert p.restore_state()["global_artifact"] is None
