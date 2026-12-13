"""Print a benchmark comparison of analysis configurations per video.

Usage: uv run python scripts/benchmark.py [--k 5]
"""

from __future__ import annotations

import argparse

from iftyedits.config import Settings
from iftyedits.services.benchmark.evaluate import evaluate_configs
from iftyedits.storage.db import Database


def main() -> None:
    """Report precision@k, mean rating and processing time for every stored configuration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    db = Database(Settings.from_env().db_path)

    def fmt(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2f}"

    for video in db.list_videos():
        print(f"{video['title']} (id {video['id']})")
        for r in evaluate_configs(db, video["id"], args.k):
            print(
                f"  {r.config_name}: candidates={r.candidates} judged={r.judged} "
                f"precision@{args.k}={fmt(r.precision_at_k)} rating={fmt(r.mean_rating)} "
                f"seconds={fmt(r.seconds)}\n    boundary_error_s={fmt(r.boundary_error)} "
                f"(n={r.boundary_references}) caption_wer={fmt(r.caption_wer)} "
                f"(n={r.caption_references}) framing_rating={fmt(r.framing_rating)} "
                f"render_seconds={fmt(r.render_seconds)}"
            )


if __name__ == "__main__":
    main()
