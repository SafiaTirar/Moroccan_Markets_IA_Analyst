"""Construit data/snapshot.duckdb, la base de l'application et de l'agent de chat.

Usage : uv run python scripts/export_snapshot.py [--source ...] [--target ...]
"""

from __future__ import annotations

import argparse
import json

from moroccan_markets_ai.analysis import dataset, snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        default=str(dataset.FQG_DATABASE),
        help="Entrepôt FQG (lecture seule)",
    )
    parser.add_argument(
        "--target", default=str(snapshot.SNAPSHOT_PATH), help="Snapshot à écrire"
    )
    args = parser.parse_args()
    counts = snapshot.export_snapshot(source=args.source, target=args.target)
    print(
        json.dumps(
            {"target": args.target, "rows": counts}, ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
