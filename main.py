"""Scrape UP Diliman College of Engineering thesis metadata into CSV."""

from __future__ import annotations

import argparse
import csv
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


BASE_URL = "https://digitalarchives.upd.edu.ph"
COLLECTION_ID = 9
EXPECTED_COLLECTION = "College of Engineering"
COLLECTION_URL = f"{BASE_URL}/collection/{COLLECTION_ID}"
PAGINATION_URL = f"{BASE_URL}/app/ajax/search_ajax.php"
DEFAULT_OUTPUT = Path("output/up_engineering_theses.csv")

HEADERS = {
    "User-Agent": (
        "UP-Engineering-Thesis-Metadata-Scraper/1.0 "
        "(academic research; public metadata only)"
    )
}


class CollectionBoundaryError(RuntimeError):
    """Raised before the scraper follows a link outside Collection 9."""


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def field_name(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def build_session() -> requests.Session:
    retry = Retry(
        total=4,
        connect=4,
        read=4,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(("GET", "POST")),
    )
    session = requests.Session()
    session.headers.update(HEADERS)
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def collection_number_from_item_url(url: str) -> int | None:
    match = re.search(r"/item/\d+/(\d+)(?:/|$)", urlparse(url).path)
    return int(match.group(1)) if match else None


def parse_listing(html: str, page_number: int) -> list[dict[str, str | int]]:
    soup = BeautifulSoup(html, "html.parser")
    rows: list[dict[str, str | int]] = []

    for anchor in soup.select("h3 a[href*='/item/']"):
        item_url = urljoin(BASE_URL, anchor.get("href", ""))
        linked_collection = collection_number_from_item_url(item_url)
        if linked_collection != COLLECTION_ID:
            raise CollectionBoundaryError(
                f"Page {page_number} linked to {item_url}, which is not Collection "
                f"{COLLECTION_ID}. Stopping before that page is explored."
            )

        item_id_match = re.search(r"/item/(\d+)/", urlparse(item_url).path)
        rows.append(
            {
                "item_id": item_id_match.group(1) if item_id_match else "",
                "collection_id": str(COLLECTION_ID),
                "collection_name": EXPECTED_COLLECTION,
                "listing_title": clean_text(anchor.get_text(" ", strip=True)),
                "listing_page": page_number,
                "url": item_url,
            }
        )

    return rows


def get_collection_page(
    session: requests.Session, timeout: float
) -> tuple[str, list[dict[str, str | int]]]:
    response = session.get(COLLECTION_URL, timeout=timeout)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    heading = soup.select_one("h2")
    collection_name = clean_text(heading.get_text(" ", strip=True)) if heading else ""
    group_id = soup.select_one("#GrpID")
    group_value = group_id.get("value", "") if isinstance(group_id, Tag) else ""

    if collection_name != EXPECTED_COLLECTION or (
        group_value and group_value != str(COLLECTION_ID)
    ):
        raise CollectionBoundaryError(
            f"Expected {EXPECTED_COLLECTION!r} (Collection {COLLECTION_ID}), but the "
            f"page identified itself as {collection_name!r} with GrpID {group_value!r}."
        )

    return collection_name, parse_listing(response.text, page_number=1)


def get_ajax_page(
    session: requests.Session, page_number: int, timeout: float
) -> list[dict[str, str | int]]:
    response = session.post(
        PAGINATION_URL,
        data={
            "AjaxRequest": "CollectionMoveToPage",
            "pagenum": str(page_number),
            "GrpID": str(COLLECTION_ID),
        },
        headers={"Referer": COLLECTION_URL, "X-Requested-With": "XMLHttpRequest"},
        timeout=timeout,
    )
    response.raise_for_status()
    try:
        listing_html = response.json()["List"]
    except (requests.exceptions.JSONDecodeError, KeyError, TypeError) as exc:
        raise RuntimeError(
            f"Unexpected pagination response for page {page_number}."
        ) from exc
    return parse_listing(listing_html, page_number)


def labeled_value(soup: BeautifulSoup, label_text: str) -> str:
    label = soup.find(
        string=lambda value: bool(value)
        and clean_text(str(value)).rstrip(":").strip().casefold() == label_text.casefold()
    )
    if not label:
        return ""
    parent = label.parent
    if not isinstance(parent, Tag):
        return ""
    # Category and access labels are nested as div > span > i; status is a
    # simple span. Search the nearest useful container in either case.
    container = parent.parent.parent if parent.name == "i" else parent
    strong = container.find("strong") if isinstance(container, Tag) else None
    if strong:
        return clean_text(strong.get_text(" ", strip=True))
    next_strong = container.find_next("strong") if isinstance(container, Tag) else None
    return clean_text(next_strong.get_text(" ", strip=True)) if next_strong else ""


def parse_item_page(html: str, item_url: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    parent_link = soup.find("a", href=re.compile(r"^/collection/\d+/?$"))
    parent_href = parent_link.get("href", "") if isinstance(parent_link, Tag) else ""
    expected_parent = f"/collection/{COLLECTION_ID}"

    if collection_number_from_item_url(item_url) != COLLECTION_ID:
        raise CollectionBoundaryError(f"Refusing to parse non-Engineering item {item_url}.")
    if not parent_href:
        raise CollectionBoundaryError(
            f"Item {item_url} has no verifiable parent-collection link."
        )
    if parent_href.rstrip("/") != expected_parent:
        raise CollectionBoundaryError(
            f"Item {item_url} points back to {parent_href}, not {expected_parent}."
        )

    data: dict[str, str] = {
        "collection_id": str(COLLECTION_ID),
        "collection_name": EXPECTED_COLLECTION,
        "status": labeled_value(soup, "Status"),
        "category_code": labeled_value(soup, "Category"),
        "access_permission": labeled_value(soup, "Access Permission"),
    }

    table = soup.select_one("table.itemTbl") or soup.find("table")
    if isinstance(table, Tag):
        for row in table.select("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            if len(cells) < 2:
                continue
            key = field_name(cells[0].get_text(" ", strip=True))
            value = clean_text(cells[1].get_text(" ", strip=True))
            if not key:
                continue
            data[key] = f"{data[key]} | {value}" if data.get(key) else value

    category_label = soup.find(
        string=lambda value: bool(value)
        and clean_text(str(value)).casefold() == "category"
    )
    if category_label and isinstance(category_label.parent, Tag):
        info = category_label.parent.parent.find_next(class_="txt-info")
        if isinstance(info, Tag):
            category_text = clean_text(info.get_text(" ", strip=True))
            code = data.get("category_code", "")
            data["category_description"] = re.sub(
                rf"^{re.escape(code)}\s*-?\s*", "", category_text
            ).strip()

    attachments = []
    for card in soup.select(".vw-file-attach"):
        link = card.select_one("a[href*='/file/']")
        if not isinstance(link, Tag):
            continue
        title = card.select_one(".vw-file-title")
        size = card.select_one(".vw-file-caption")
        attachments.append(
            {
                "title": clean_text(title.get_text(" ", strip=True)) if title else "",
                "size": clean_text(size.get_text(" ", strip=True)) if size else "",
                "url": urljoin(BASE_URL, link.get("href", "")),
            }
        )

    data["file_titles"] = " | ".join(item["title"] for item in attachments)
    data["file_sizes"] = " | ".join(item["size"] for item in attachments)
    data["file_urls"] = " | ".join(item["url"] for item in attachments)
    return data


def fetch_item(
    session: requests.Session, item: dict[str, str | int], timeout: float
) -> dict[str, str | int]:
    item_url = str(item["url"])
    response = session.get(
        item_url, headers={"Referer": COLLECTION_URL}, timeout=timeout
    )
    response.raise_for_status()
    return {**item, **parse_item_page(response.text, item_url)}


def ordered_fieldnames(rows: list[dict[str, str | int]]) -> list[str]:
    preferred = [
        "item_id",
        "resource_title",
        "personal_name",
        "date_issued",
        "degree_course",
        "abstract",
        "keyword",
        "material_type",
        "language",
        "status",
        "category_code",
        "category_description",
        "access_permission",
        "file_titles",
        "file_sizes",
        "file_urls",
        "collection_id",
        "collection_name",
        "listing_page",
        "listing_title",
        "url",
        "scrape_error",
    ]
    available = set().union(*(row.keys() for row in rows))
    return [name for name in preferred if name in available] + sorted(
        available - set(preferred)
    )


def write_csv(rows: list[dict[str, str | int]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_suffix(output_path.suffix + ".tmp")
    with temporary_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=ordered_fieldnames(rows))
        writer.writeheader()
        writer.writerows(rows)
    temporary_path.replace(output_path)


def scrape(limit: int, output_path: Path, delay: float, timeout: float) -> int:
    if limit < 0:
        raise ValueError("--limit must be 0 (all) or a positive integer.")
    if delay < 0:
        raise ValueError("--delay cannot be negative.")
    if timeout <= 0:
        raise ValueError("--timeout must be greater than zero.")

    session = build_session()
    collection_name, current_items = get_collection_page(session, timeout)
    print(f"Verified Collection {COLLECTION_ID}: {collection_name}")

    rows: list[dict[str, str | int]] = []
    seen_urls: set[str] = set()
    page_number = 1

    while current_items and (limit == 0 or len(rows) < limit):
        page_urls = {str(item["url"]) for item in current_items}
        if page_urls and page_urls.issubset(seen_urls):
            print(f"Page {page_number} repeated previously seen items; stopping.")
            break

        print(f"Page {page_number}: {len(current_items)} studies")
        for item in current_items:
            if limit and len(rows) >= limit:
                break
            item_url = str(item["url"])
            if item_url in seen_urls:
                continue
            seen_urls.add(item_url)
            print(f"  [{len(rows) + 1}] {item['listing_title']}")
            try:
                row = fetch_item(session, item, timeout)
            except CollectionBoundaryError:
                raise
            except requests.RequestException as exc:
                row = {**item, "scrape_error": str(exc)}
            rows.append(row)
            if delay:
                time.sleep(delay)

        if limit and len(rows) >= limit:
            break
        page_number += 1
        if delay:
            time.sleep(delay)
        current_items = get_ajax_page(session, page_number, timeout)

    if not rows:
        print("No studies were found; no CSV was written.")
        return 0

    write_csv(rows, output_path)
    print(f"Saved {len(rows)} studies to {output_path.resolve()}")
    return len(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Scrape public metadata for UP Diliman College of Engineering theses."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="maximum studies to scrape; 0 means all available studies (default: 0)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"CSV path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.25,
        help="seconds between requests (default: 0.25)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="per-request timeout in seconds (default: 30)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    try:
        scrape(arguments.limit, arguments.output, arguments.delay, arguments.timeout)
    except (
        CollectionBoundaryError,
        ValueError,
        RuntimeError,
        requests.RequestException,
    ) as error:
        raise SystemExit(f"Stopped: {error}") from error
