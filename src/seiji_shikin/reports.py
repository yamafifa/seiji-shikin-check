"""元の報告書の一覧から、党の詳しい画面が読む web/src/reports.json を作る。

党と年ごとに、総務省の PDF の URL と、「本部・支部への交付金」などが始まるページを書く。
どの党の団体かは data/sources.toml だけで決める。PDF は開かず、どこにもつながない。

python -m seiji_shikin.reports
"""

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from seiji_shikin.collect import (
    FILES_FILE,
    LOCAL,
    MANIFEST_FILE,
    REPORT,
    SOURCES_FILE,
    UNKNOWN,
    Listing,
    Sources,
    count_problems,
    load_files,
    load_sources,
    party_of,
)
from seiji_shikin.fetch import ORIGIN, FetchError, Store, check_contents, one_writer, write_whole
from seiji_shikin.figures import FigureError
from seiji_shikin.screen import screen_bytes
from seiji_shikin.sorting import NotConfirmedError, Page, load_all, report_listings

REPORTS_FILE = Path("web/src/reports.json")
# 様式の番号と、画面のデータでの名前
STARTS = {15: "activities", 16: "transfers"}
# ファイル名に人の名前などが入った URL を書かないよう、使える文字も決める
_PDF_URL = re.compile(re.escape(ORIGIN) + r"/[A-Za-z0-9_/-]+\.pdf")


def make_reports(
    sources: Sources,
    years: Mapping[str, list[Listing]],
    urls: Mapping[str, str],
    pages: Mapping[tuple[str, str], Sequence[Page]],
) -> dict[str, object]:
    """urls は、取った記録にある PDF の URL。pages は、収支報告書の仕分けの結果。"""
    if {year.year for year in sources.years} != set(years):
        raise FetchError(f"{SOURCES_FILE} と {FILES_FILE} の年が違う")
    for year in sources.years:
        if problems := count_problems(year, years[year.year]):
            raise FetchError(f"{year.year} の{problems[0]}")
    if {(year, listing.org) for year, listing in report_listings(dict(years))} != set(pages):
        raise FetchError("報告書の一覧と、ページの仕分けの団体が違う")

    rows = []
    found: set[tuple[str, str, str, str]] = set()
    for year in sources.years:
        for listing in years[year.year]:
            party = party_of(sources, listing.role, listing.org)
            if party == UNKNOWN:
                raise FetchError(f"どの党の団体か分からない: {listing.org}")
            # 画面は、年・党・種類で1つの報告書を探す。2つあると、片方が黙って消える
            key = (year.year, party, listing.role, listing.kind)
            if key in found:
                raise FetchError(f"同じ党の同じ報告書が2つある: {' '.join(key)}")
            found.add(key)
            # 使途等報告書は中身を読んでいないので、ページは分からない
            sorted_pages = pages[year.year, listing.org] if listing.kind == REPORT else ()
            for file in listing.files:
                _check(file.url, urls.get(file.name), file.name)
                check_contents(file.contents, file.name)
            rows.append(
                {
                    "year": year.year,
                    "party": party,
                    "role": listing.role,
                    "org": listing.org,
                    "kind": listing.kind,
                    "files": [{"url": f.url, "contents": f.contents} for f in listing.files],
                    **{name: _starts(listing, sorted_pages, form) for form, name in STARTS.items()},
                }
            )
    return {
        "years": sorted(years, reverse=True),
        "parties": list(dict.fromkeys(sources.parties.values())),
        "reports": rows,
    }


def _check(url: str, recorded: str | None, name: str) -> None:
    """総務省の PDF で、取った記録と同じ URL か。画面のリンクになるので、違えば書かない。"""
    if recorded is None:
        raise FetchError(f"取った記録に無い PDF: {name}")
    if url != recorded:
        raise FetchError(f"一覧と、取った記録の URL が違う: {name}")
    if not _PDF_URL.fullmatch(url):
        raise FetchError(f"総務省の PDF の URL ではない: {name}")


def _starts(listing: Listing, pages: Sequence[Page], form: int) -> list[dict[str, int]]:
    """その様式が始まるページ。いくつかの PDF にまたがるときは、PDF ごとに1つ。"""
    for page in pages:
        # 黙って飛ばすと、違うページを始まりにするか、ページが無いことになる
        if page.form is None:
            raise FetchError(f"様式の番号が分からない: {page.pdf} の {page.page} ページ")
    first: dict[str, int] = {}
    for page in pages:
        if page.form == form:
            first.setdefault(page.pdf, page.page)
    parts = {file.name: part for part, file in enumerate(listing.files, 1)}
    return [{"part": parts[pdf], "page": page} for pdf, page in first.items()]


def make_from_files() -> dict[str, object]:
    records = Store(LOCAL, MANIFEST_FILE).records
    return make_reports(
        load_sources(SOURCES_FILE),
        load_files(FILES_FILE),
        {name: record.url for name, record in records.items()},
        load_all(),
    )


def main() -> int:
    argparse.ArgumentParser(description="元の報告書のリンクのデータを作る").parse_args()
    try:
        with one_writer(LOCAL):
            write_whole(REPORTS_FILE, screen_bytes(make_from_files()))
    except (
        FetchError,
        FigureError,
        NotConfirmedError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
    ) as error:
        print(f"止めた: {error}", file=sys.stderr)
        return 1
    print(f"{REPORTS_FILE} を書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main())
