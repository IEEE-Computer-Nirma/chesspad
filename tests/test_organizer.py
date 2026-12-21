from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import pytest

from organizer.verify_submission import approve, check, load_ledger


def test_approve_and_verify_submission(tmp_path: Path):
    reference = tmp_path / "clean-kit"
    (reference / "workshop").mkdir(parents=True)
    (reference / "workshop" / "starter.py").write_text("WEIGHT = 1\n")
    (reference / "workshop" / "engine.py").write_text("# official runtime\n")
    (reference / "my_agent.py").write_text("WEIGHT = 1\n")
    (reference / "README.md").write_text("Participant kit\n")
    (reference / ".gitignore").write_text(".venv/\n")
    participant = tmp_path / "team-kit"
    copytree(reference, participant)
    (participant / ".gitignore").unlink()
    agent = participant / "my_agent.py"
    ledger = tmp_path / "approvals.json"
    args = SimpleNamespace(team="alpha", reference=reference, ledger=ledger, file=agent,
                           folder=participant, comparison="Reviewed change", replace=False)

    agent.write_text("# cosmetic comment\nWEIGHT = 1\n")
    with pytest.raises(ValueError, match="matches the starter"):
        approve(args)
    assert not ledger.exists()

    approved = "WEIGHT = 5\n"
    agent.write_text(approved)
    approve(args)
    locked = load_ledger(ledger)
    check(args)

    agent.write_text("WEIGHT = 4\n")
    with pytest.raises(ValueError, match="already has a locked submission"):
        approve(args)
    assert load_ledger(ledger) == locked
    with pytest.raises(ValueError, match="Agent hash mismatch"):
        check(args)
    agent.write_text(approved)

    runtime = participant / "workshop" / "engine.py"
    original = runtime.read_bytes()
    runtime.write_text("# modified runtime\n")
    with pytest.raises(ValueError, match="Official kit mismatch"):
        check(args)
    runtime.write_bytes(original)

    (participant / "chess.py").write_text("# unexpected module\n")
    with pytest.raises(ValueError, match="Unexpected executable module"):
        check(args)
