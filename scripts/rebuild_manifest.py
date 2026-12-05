"""Reconstruit data/raw/ammc/corpus/download_manifest.csv depuis fqg_pdf_sources.json.

Le manifeste n'est pas versionne (data/raw/ est ignore par Git). Sur un clone
neuf, lancer ce script avant `uv run fqg-warehouse` :

    uv run python scripts/rebuild_manifest.py
"""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "config/quality/ammc/fqg_pdf_sources.json"
OUTPUT = ROOT / "data/raw/ammc/corpus/download_manifest.csv"


def main() -> None:
    reports = json.loads(SOURCES.read_text(encoding="utf-8"))["reports"]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["company_id", "exercise_year", "sha256", "pdf_relative_path"])
        for report in reports:
            writer.writerow(
                [
                    report["company"],
                    report["report_year"],
                    report["pdf_sha256"],
                    report["pdf_relative_path"],
                ]
            )
    print(f"{len(reports)} PDF ecrits dans {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
