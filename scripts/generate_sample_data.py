"""Generate the SIMULATED sample dataset and export sample deliverables.

Creates two synthetic surveys in the configured SQLite database:
  ACSSLS-SIM-001  (seed 42,  profile variant 0)
  ACSSLS-SIM-002  (seed 137, profile variant 1)
Every packet is tagged SIMULATED in raw_sensor_readings, processed_readings and
surveys; reports and file names carry a SIMULATED marker.

Exports into data/sample/ (or --out):
  <survey>_raw.csv, <survey>_processed.csv, <survey>_events.csv
  <survey>_SIMULATED_report.pdf
  telemetry_sample.jsonl   (verbatim raw MQTT payloads of ACSSLS-SIM-001)

Usage:
    python scripts/generate_sample_data.py [--db PATH] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from acssls import config  # noqa: E402
from acssls.analytics import quality_summary  # noqa: E402
from acssls.database import Database  # noqa: E402
from acssls.reporting import (  # noqa: E402
    build_pdf_report,
    events_csv_bytes,
    processed_csv_bytes,
    raw_csv_bytes,
    report_basename,
)
from acssls.sample_data import generate_sample_dataset  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate SIMULATED ACSSLS sample surveys and export sample files.")
    parser.add_argument("--db", default=None, help="SQLite database path (default: data/acssls.db)")
    parser.add_argument("--out", default=None, help="Export directory (default: data/sample)")
    args = parser.parse_args(argv)

    config.ensure_dirs()
    db = Database(args.db)
    out_dir = Path(args.out) if args.out else config.sample_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    survey_ids = generate_sample_dataset(db)
    print(f"Database: {db.path}")
    print(f"SIMULATED sample surveys: {', '.join(survey_ids)}")

    # Remove the earlier ad-hoc smoke-test artefact if it is still around.
    smoke = out_dir / "_smoke_report.pdf"
    if smoke.exists():
        smoke.unlink()

    for sid in survey_ids:
        survey = db.get_survey(sid)
        raw_bytes = raw_csv_bytes(db, sid)
        proc_bytes = processed_csv_bytes(db, sid)
        events_bytes = events_csv_bytes(db, sid)
        pdf_bytes = build_pdf_report(db, sid)
        files = {
            f"{sid}_raw.csv": raw_bytes,
            f"{sid}_processed.csv": proc_bytes,
            f"{sid}_events.csv": events_bytes,
            f"{report_basename(survey)}.pdf": pdf_bytes,
        }
        for name, data in files.items():
            (out_dir / name).write_bytes(data)
        q = quality_summary(db.fetch_raw_df(sid), db.fetch_processed_df(sid))
        print(
            f"  {sid}: {q['packets_received']} packets, {q['valid_packets']} valid, {q['invalid_packets']} invalid, "
            f"{q['missing_packets']} missing, {q['outliers']} outlier(s), score {q['quality_score']}/100"
        )
        for name, data in files.items():
            print(f"    wrote {out_dir / name} ({len(data) / 1024:.1f} KB)")

    # Sample MQTT payload stream (exact stored raw_json, one JSON object per line).
    jsonl_path = out_dir / "telemetry_sample.jsonl"
    raw_df = db.fetch_raw_df(survey_ids[0])
    lines = [row for row in raw_df["raw_json"].tolist() if isinstance(row, str) and row.strip()]
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as fh:
        for line in lines:
            json.loads(line)  # sanity check: every stored payload must be valid JSON
            fh.write(line + "\n")
    print(f"    wrote {jsonl_path} ({len(lines)} SIMULATED MQTT payloads from {survey_ids[0]})")
    print("All generated data is SIMULATED and must not be presented as real survey measurements.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
