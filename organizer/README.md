# External-agent competition organizer workflow

This workflow is for a ChessPad tournament where teams develop their own Python strategy in a distributed participant kit and the organizer approves the source before play. Keep approval ledgers and original submissions in organizer-controlled storage outside the public repository. Share only match IDs, public team IDs and approved SHA-256 fingerprints with the corresponding teams. Deliver team keys privately.

## Prepare tournament credentials

1. Set a strong private `ADMIN_API_KEY` and `CHESS_COMPETITION_SECURITY=1` in the deployed ChessPad environment. The server requires an admin key in competition-security mode and rejects legacy short-format team keys. New and rotated team keys use a 128-bit random suffix.
2. Rotate previously issued team keys from the admin UI before creating fresh competition matches. Do not reuse player tokens from earlier practice matches. Assigned team seats do not accept passcodes. Verify that a new test key works and an old one fails. Confirm administrator authentication with a private test login.
3. The HTTP login failure limit is 30 failures per client address within 60 seconds. Existing player tokens remain usable during team-login throttling. Configure trusted proxy forwarding and an edge limiter for multiple service instances. Rehearse on the campus network and confirm the production instance is running the deployment.
4. For pre-assigned teams, consider `first_move` clock start so the clock does not run before both agents are ready. Use a staging match to rehearse normal play, reconnection, linked blitz tiebreaks and a server restart with durable SQLite storage. Graceful shutdown checkpoints elapsed time and downtime is paused. After an abrupt crash, review the most recent stored clock balances before continuing.
5. Use distinct knockout round names. Rehearse an odd-team bracket and confirm the bye re-enters the next round automatically. Test an archived active match, a linked blitz abort, and an off-turn draw claim before opening the bracket. For an existing round created before persisted byes were introduced, reconstruct the bracket manually using the original bye announcement.

## Review and lock the participant strategy

Use the clean distributed kit as your reference. It should have `my_agent.py` at the root and `workshop/starter.py` alongside the rest of the workshop runtime. The standalone checker uses the standard library and does not import or execute participant code.

1. Read the candidate source against the tournament rules and review a substantive strategy improvement with a reproducible before/after comparison. Reject a starter-only or cosmetic submission. Run the participant kit's preflight on an isolated machine without organizer credentials or private files.
2. Record the approved source bytes with the organizer's review notes. Keep one authoritative ledger and preserve the exact approved file, including line endings.

```bash
python organizer/verify_submission.py --reference /path/to/clean-kit --ledger /private/approvals.json approve TEAM_ID /path/to/reviewed/my_agent.py --comparison "Reviewed original heuristic and before/after comparison"
```

3. Independently verify the approved agent and supplied runtime on the operator's machine at check-in. A changed source file, changed runtime file or unexpected executable module fails the check.

```bash
python organizer/verify_submission.py --reference /path/to/clean-kit --ledger /private/approvals.json check TEAM_ID /path/to/team-kit
```

4. Supply the approved public SHA-256 along with the team ID and match ID. In a participant client that supports approval fingerprints, the operator launches with `--team TEAM_ID --approved-sha256 APPROVED_HASH` and enters their team key privately. Preserve the exact approved source for every round.

The checker records organizer approval and verifies local files. Participant-controlled computers and their logs are not remote attestation. Supervise the launch process or run approved strategies on organizer-controlled machines for stronger enforcement. ChessPad remains authoritative for the official match outcome, including capture points and any linked tiebreak.
