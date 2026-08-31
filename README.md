# UP Diliman Engineering Thesis Scraper

This small project downloads public thesis metadata from the [UP Diliman Digital Archives College of Engineering collection](https://digitalarchives.upd.edu.ph/collection/9), writes it to CSV, and applies explainable Computer Science-related flags without using AI.

The scraper is intentionally locked to Collection 9. It validates the collection heading, hidden collection identifier, listing links, and each detail page's parent collection. If the site sends it outside the College of Engineering collection, it stops before continuing.

## Setup

Python 3.10 or newer is recommended.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

On macOS or Linux, activate the environment with `source .venv/bin/activate`.

## Scrape metadata

Scrape a quick sample of 25 studies:

```powershell
python main.py --limit 25
```

Scrape every available study:

```powershell
python main.py --limit 0
```

The default file is `output/up_engineering_theses.csv`. Use `--output another/path.csv` to change it. `--delay` controls the polite pause between requests.

The script first loads the normal collection page, then uses the same AJAX pagination request as the website. Normal pagination URLs are not sufficient because the site's numbered links are JavaScript-controlled.

CSV fields include the complete labeled metadata table and useful page-level fields: title, author, date, abstract, degree, keywords, language, status, category, access permission, attached-file labels/sizes/URLs, collection, listing page, item ID, and source URL. A failed detail request is retained with a `scrape_error` value instead of silently disappearing.

## Apply CS-related flags without AI

```powershell
python classify_csv.py
```

This reads the scraper's default CSV and writes `output/up_engineering_theses_classified.csv`. It also creates review batches of 40 rows under `output/review_batches/`, which are easier to give to Codex one at a time. Disable batches with `--batch-size 0` or change their size with `--batch-size N`.

Each row receives:

- `cs_flag`: `likely_cs`, `uncertain`, or `not_cs`
- `classification_score`: the weighted rule score
- `classification_reasons`: every matched category, phrase, source field, and score contribution
- `codex_review`: an intentionally blank field for a later manual or Codex decision

For example, a reason such as `artificial_intelligence: machine learning in title (+4)` explains exactly why the script raised the flag. This is topic classification, not sentiment analysis.

Matches in titles count more than matches buried in abstracts. Explicit keyword and degree-course matches are also strong. The inclusive vocabulary covers software, algorithms, AI, hardware, embedded systems, communications, robotics, signal processing, simulations, GIS, community technology, and other applied-computing areas. A record with no recognized phrase is `not_cs`; a weak abstract-only match is `uncertain` rather than being forced into a binary answer.

The vocabulary lives in [`cs_indicators.json`](cs_indicators.json), not in the Python code. It is organized around the [ACM Computing Classification System](https://dl.acm.org/ccs) and the [ACM/IEEE-CS/AAAI CS2023 knowledge areas](https://csed.acm.org/knowledge-areas/). Edit that one file to add local terminology, acronyms, or emerging topics.

No finite keyword file can identify every CS thesis perfectly. The reason and review columns are there so broad matching remains auditable and borderline records can be corrected quickly.

## Useful options

```text
python main.py --help
python classify_csv.py --help
```

For a 1,000-row CSV, the local classifier has no practical difficulty. Codex can also inspect a file of that size programmatically, but reviewing the generated batches is more reliable than placing 1,000 full abstracts into one chat prompt.

## Responsible use

The project reads public metadata and stores links to attached files; it does not download thesis PDFs. Keep a nonzero request delay, avoid repeatedly scraping the full collection, and follow UP Diliman's applicable policies.
