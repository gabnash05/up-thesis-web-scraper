"""Apply explainable, non-AI Computer Science topic flags to a scraped CSV."""

from __future__ import annotations

import argparse
import csv
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path


INDICATORS_PATH = Path(__file__).with_name("cs_indicators.json")
DEFAULT_INPUT = Path("output/up_engineering_theses.csv")
DEFAULT_OUTPUT = Path("output/up_engineering_theses_classified.csv")

# Concise, author-supplied fields are stronger evidence than an abstract mention.
FIELD_WEIGHTS = {
    "title": 4,
    "keyword": 3,
    "degree_course": 3,
    "abstract": 1,
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[-_/]", " ", text)
    return re.sub(r"[^a-z0-9+#.]+", " ", text).strip()


@lru_cache(maxsize=None)
def phrase_needle(phrase: str) -> str:
    return f" {normalize(phrase)} "


def contains_phrase(text: str, phrase: str) -> bool:
    if not phrase.strip():
        return False
    return phrase_needle(phrase) in text


def load_indicators(path: Path) -> dict[str, list[str]]:
    with path.open(encoding="utf-8") as handle:
        document = json.load(handle)
    categories = document.get("categories")
    if not isinstance(categories, dict) or not categories:
        raise ValueError(f"{path} must contain a non-empty 'categories' object.")
    return {
        str(category): [str(term) for term in terms]
        for category, terms in categories.items()
        if isinstance(terms, list)
    }


def classify_row(
    row: dict[str, str], categories: dict[str, list[str]], likely_threshold: int
) -> tuple[str, int, str]:
    fields: dict[str, str] = {}
    title = row.get("resource_title") or row.get("listing_title", "")
    if title:
        fields["title"] = f" {normalize(title)} "
    for source in ("keyword", "degree_course", "abstract"):
        if row.get(source):
            fields[source] = f" {normalize(row[source])} "

    matches: list[tuple[str, str, str, int]] = []
    for category, terms in categories.items():
        for term in terms:
            for source, text in fields.items():
                if contains_phrase(text, term):
                    matches.append((category, term, source, FIELD_WEIGHTS[source]))

    score = sum(match[3] for match in matches)
    if score >= likely_threshold:
        flag = "likely_cs"
    elif score > 0:
        flag = "uncertain"
    else:
        flag = "not_cs"

    reasons = "; ".join(
        f"{category}: {term} in {source} (+{weight})"
        for category, term, source, weight in matches
    )
    return flag, score, reasons


def write_rows(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with temporary_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    temporary_path.replace(path)


def write_review_batches(
    rows: list[dict[str, str]], fieldnames: list[str], batch_size: int, batch_dir: Path
) -> int:
    if batch_size <= 0:
        return 0
    if batch_dir.exists():
        for old_batch in batch_dir.glob("review_batch_*.csv"):
            old_batch.unlink()
    batch_count = 0
    for start in range(0, len(rows), batch_size):
        batch_count += 1
        path = batch_dir / f"review_batch_{batch_count:03d}.csv"
        write_rows(path, rows[start : start + batch_size], fieldnames)
    return batch_count


def classify_csv(
    input_path: Path,
    output_path: Path,
    indicators_path: Path,
    likely_threshold: int,
    batch_size: int,
    batch_dir: Path,
) -> int:
    categories = load_indicators(indicators_path)
    with input_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{input_path} has no CSV header.")
        rows = list(reader)
        original_fields = list(reader.fieldnames)

    classified_rows: list[dict[str, str]] = []
    for row in rows:
        flag, score, reasons = classify_row(row, categories, likely_threshold)
        classified_rows.append(
            {
                **row,
                "cs_flag": flag,
                "classification_score": str(score),
                "classification_reasons": reasons,
                "codex_review": "",
            }
        )

    added_fields = [
        "cs_flag",
        "classification_score",
        "classification_reasons",
        "codex_review",
    ]
    fieldnames = [
        field for field in original_fields if field not in added_fields
    ] + added_fields
    write_rows(output_path, classified_rows, fieldnames)
    batches = write_review_batches(
        classified_rows, fieldnames, batch_size, batch_dir
    )
    print(f"Classified {len(classified_rows)} rows into {output_path.resolve()}")
    if batches:
        print(f"Created {batches} Codex-sized review batches in {batch_dir.resolve()}")
    return len(classified_rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Flag CS-related theses using an editable topic vocabulary; no AI is used."
        )
    )
    parser.add_argument("input", nargs="?", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--indicators", type=Path, default=INDICATORS_PATH)
    parser.add_argument(
        "--likely-threshold",
        type=int,
        default=3,
        help="minimum weighted score for likely_cs (default: 3)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=40,
        help="rows per Codex review file; 0 disables batches (default: 40)",
    )
    parser.add_argument(
        "--batch-dir", type=Path, default=Path("output/review_batches")
    )
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    if arguments.likely_threshold < 1:
        raise SystemExit("--likely-threshold must be at least 1.")
    if arguments.batch_size < 0:
        raise SystemExit("--batch-size must be 0 or a positive integer.")
    classify_csv(
        arguments.input,
        arguments.output,
        arguments.indicators,
        arguments.likely_threshold,
        arguments.batch_size,
        arguments.batch_dir,
    )
