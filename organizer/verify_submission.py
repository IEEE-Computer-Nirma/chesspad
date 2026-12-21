"""Organizer-only approval ledger and independent check-in verification."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
DEFAULT_REFERENCE = HERE.parent / "ChessPad Participant Kit"
DEFAULT_LEDGER = HERE / "approvals.json"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_tree(path):
    return ast.dump(ast.parse(path.read_bytes(), filename=str(path)), include_attributes=False)


def load_ledger(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def approvals_save(path, ledger):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def approve(args):
    if args.file.name != "my_agent.py" or args.file.is_symlink():
        raise ValueError("Submit a regular file named my_agent.py.")
    if code_tree(args.file) == code_tree(args.reference / "workshop" / "starter.py"):
        raise ValueError("The submission matches the starter's code. Require a substantive strategy improvement.")
    comparison = args.comparison.strip()
    if not comparison:
        raise ValueError("Record the reviewed before/after comparison and what the team explained.")
    ledger = load_ledger(args.ledger)
    fingerprint = digest(args.file)
    existing = ledger.get(args.team)
    if existing and existing["agent_sha256"] != fingerprint and not args.replace:
        raise ValueError("This team already has a locked submission. Use --replace only after approved correction before the lock deadline.")
    ledger[args.team] = {"agent_sha256": fingerprint, "comparison": comparison}
    approvals_save(args.ledger, ledger)
    print("Approved", args.team, fingerprint)


def check(args):
    ledger = load_ledger(args.ledger)
    if args.team not in ledger:
        raise ValueError("No approved file recorded for that team.")
    expected = ledger[args.team]["agent_sha256"]
    actual_agent = args.folder / "my_agent.py"
    if actual_agent.is_symlink() or digest(actual_agent) != expected:
        raise ValueError("Agent hash mismatch. Restore the exact approved submission.")
    protected = [path for folder in (args.reference, args.reference / "workshop")
                 for path in folder.iterdir() if path.is_file()
                 and not path.name.startswith(".") and path.name != "my_agent.py"
                 and path.suffix not in (".bak", ".pgn", ".jsonl", ".pyc")]
    if (args.folder / "workshop").is_symlink():
        raise ValueError("Workshop runtime must be a regular directory.")
    for source in protected:
        relative = source.relative_to(args.reference)
        candidate = args.folder / relative
        if candidate.is_symlink() or not candidate.is_file() or digest(candidate) != digest(source):
            raise ValueError(f"Official kit mismatch: {relative}")
    allowed = {path.relative_to(args.reference) for path in protected} | {Path("my_agent.py")}
    for folder in (args.folder, args.folder / "workshop"):
        for entry in folder.iterdir():
            # Generated logs and the virtual environment are outside the supplied Python modules.
            if entry.is_file() and entry.suffix in (".py", ".pyc", ".pyd", ".so"):
                if entry.relative_to(args.folder) not in allowed:
                    raise ValueError(f"Unexpected executable module: {entry.name}")
            if entry.is_dir() and (entry / "__init__.py").exists() and entry != args.folder / "workshop":
                raise ValueError(f"Unexpected package: {entry.name}")
    print("CHECKED", args.team, expected)
    print("Launch with --team", args.team, "--approved-sha256", expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    commands = parser.add_subparsers(dest="command", required=True)
    approval = commands.add_parser("approve", help="Record a human-reviewed submission")
    approval.add_argument("team")
    approval.add_argument("file", type=Path)
    approval.add_argument("--comparison", required=True)
    approval.add_argument("--replace", action="store_true")
    verify = commands.add_parser("check", help="Independently check the approved agent and runtime")
    verify.add_argument("team")
    verify.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9-]+", args.team):
        parser.error("Expected the public ChessPad team ID.")
    if not (args.reference / "workshop" / "starter.py").is_file():
        parser.error("Reference must be a clean extracted copy of the final participant ZIP.")
    try:
        (approve if args.command == "approve" else check)(args)
    except (ValueError, OSError, SyntaxError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")


if __name__ == "__main__":
    main()
