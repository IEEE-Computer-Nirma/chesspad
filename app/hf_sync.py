"""Persistent match log & team registry sync with Hugging Face Datasets."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

from app.config import settings

logger = logging.getLogger("arenachess.hf_sync")


class HFDatasetSync:
    """Uploads completed match logs, PGNs, results.jsonl, and teams.json to HF Datasets."""

    def __init__(
        self,
        token: Optional[str] = None,
        repo_id: Optional[str] = None,
    ) -> None:
        self.token = token if token is not None else settings.hf_token
        self.repo_id = repo_id if repo_id is not None else settings.hf_dataset_repo

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.repo_id)

    def _get_api(self):
        from huggingface_hub import HfApi
        return HfApi(token=self.token)

    def _upload_bytes_sync(self, path_in_repo: str, data: bytes, commit_message: str) -> None:
        if not self.enabled:
            return
        api = self._get_api()
        api.upload_file(
            path_or_fileobj=data,
            path_in_repo=path_in_repo,
            repo_id=self.repo_id,
            repo_type="dataset",
            commit_message=commit_message,
        )

    async def upload_completed_match(
        self,
        match_id: str,
        match_state: dict[str, Any],
        pgn_str: str,
        all_results: list[dict[str, Any]],
    ) -> None:
        if not self.enabled:
            return

        def _work() -> None:
            try:
                match_bytes = json.dumps(match_state, indent=2).encode("utf-8")
                self._upload_bytes_sync(
                    f"matches/{match_id}.json",
                    match_bytes,
                    f"Log completed match {match_id}",
                )
                self._upload_bytes_sync(
                    f"pgn/{match_id}.pgn",
                    pgn_str.encode("utf-8"),
                    f"Log PGN for match {match_id}",
                )
                jsonl_lines = "\n".join(json.dumps(r) for r in all_results) + ("\n" if all_results else "")
                self._upload_bytes_sync(
                    "results.jsonl",
                    jsonl_lines.encode("utf-8"),
                    f"Update results.jsonl after {match_id}",
                )
            except Exception as exc:
                logger.warning("HF dataset match upload failed for %s: %s", match_id, exc)

        await asyncio.to_thread(_work)

    async def upload_teams(self, teams: list[dict[str, Any]]) -> None:
        if not self.enabled:
            return

        def _work() -> None:
            try:
                payload = json.dumps(teams, indent=2).encode("utf-8")
                self._upload_bytes_sync("teams.json", payload, "Update registered teams")
            except Exception as exc:
                logger.warning("HF dataset teams upload failed: %s", exc)

        await asyncio.to_thread(_work)

    def download_json_sync(self, filename: str) -> Optional[Any]:
        text = self.download_text_sync(filename)
        if not text:
            return None
        try:
            if filename.endswith(".jsonl"):
                return [json.loads(line) for line in text.splitlines() if line.strip()]
            return json.loads(text)
        except Exception as exc:
            logger.info("Failed parsing %s from HF dataset: %s", filename, exc)
            return None

    def download_text_sync(self, filename: str) -> Optional[str]:
        if not self.repo_id:
            return None
        try:
            from huggingface_hub import hf_hub_download
            local_path = hf_hub_download(
                repo_id=self.repo_id,
                filename=filename,
                repo_type="dataset",
                token=self.token or None,
            )
            with open(local_path, "r", encoding="utf-8") as fh:
                content = fh.read().strip()
                return content if content else None
        except Exception as exc:
            logger.info("Skipping restore of %s from HF dataset: %s", filename, exc)
            return None
