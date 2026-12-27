"""County maps of collector coverage and index-walk completeness.

    cd "/Users/mpiers/Dropbox (Personal)/conservation_easement/utilities/code"
    python3 -m county_scraper.coverage_maps

Writes
    outdata/county_coverage.csv        one row per county with code written
    outdata/county_coverage_maps.html  two maps, offline (plotly inlined)

Map A -- which counties have collector code
    A county "has code" when it is a row in one of the collector lists
    (publicsearch, tyler, eagleweb, countyfusion, landex, ava), is served by a
    one-off script (alis_collect -> Barnstable, pa_chester_scraper -> Chester),
    or has a rawdata directory. A list row with a blank Document Type, a
    town-level office, or an index the project does not run is "found, not
    configured": the collector exists but has not been pointed at it.

Map B -- how much of the county's index has been walked
    Measured from the index, never from downloaded PDFs (many counties are
    index-only because copies cost money). The best evidence available wins:

    ava       searches.csv records the portal's own match count. Share =
              indexed rows / reported total, per document type; a type whose
              search chain ran to its end counts as 100%.
    landex    The August 2026 page-1-only scrape (rawdata/landex_other_00_25.csv)
              is the only walk. A month counts as read when its OTHER search
              returned 1-49 rows (50 = page cap hit, 0 = the post-12-Aug
              failure mode). Share = months read / 312 (2000-2025).
    span      Everything else: no total is recorded, so share = years
              1980-2025 with at least one indexed record / 46. An index at
              the ~10,000-row cap is reported as "capped" instead, because
              its rows are spread across all years and a full year span says
              nothing about how much was missed.
"""
from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd

from . import paths
from .build_master_list import (County, TRUNCATION_SUSPECT_AT, load_census,
                                resolve_dir, squash_name)

HERE = Path(__file__).resolve().parent
OUTDATA = paths.PROJECT_ROOT / "outdata"
GEOJSON = HERE / "reference" / "geojson-counties-fips.json"
LANDEX_SCRAPE = paths.RAWDATA / "landex_other_00_25.csv"

SPAN_YEARS = range(1980, 2026)            # 46 years
LANDEX_MONTHS = 26 * 12                   # 2000-01 .. 2025-12
LANDEX_PAGE = 50

PLATFORM_LABEL = {
    "publicsearch": "PublicSearch (Kofile)",
    "tyler": "Tyler / tylerhost",
    "eagleweb": "EagleWeb",
    "countyfusion": "CountyFusion (GovOS)",
    "landex": "LANDEX Webstore (PA)",
    "ava": "Fidlar AVA",
    "idocmarket": "iDocMarket",
    "cott": "Cott eSearch",
    "nebraska": "Nebraska Deeds Online",
    "va_sra": "Virginia SRA (holder search)",
    "recordhub": "Cott RecordHub",
    "avenu": "Avenu / USLandRecords",
    "acclaim": "AcclaimWeb (Harris)",
    "landmark": "LandmarkWeb (Pioneer)",
    "landmark_capture": "LandmarkWeb manual capture",
    "okcr": "OKCountyRecords (API)",
    "delta": "Delta Computer Systems",
    "tcr": "theCountyRecorder.com",
    "logan": "Logan Systems (NC)",
    "bis": "BIS The Lookup (NC)",
    "alaska": "Alaska DNR Recorder",
    "doxpop": "Doxpop (IN)",
    "helion": "Helion Digital Research Room",
    "cogov": "CoGov (OK)",
    "blocked": "No automation",
    "custom": "One-off script",
}


# --------------------------------------------------------------------------
# which counties have code
# --------------------------------------------------------------------------

def _read(name: str) -> list[dict]:
    return _read_path(HERE / name)


def _read_path(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return [{(k or "").strip(): (v or "").strip() for k, v in r.items()}
                for r in csv.DictReader(fh)]


TCR_COUNTIES = {
    "AZ": ["Cochise", "Graham", "Greenlee", "La Paz", "Navajo", "Santa Cruz"],
    "CO": ["Baca", "Cheyenne", "Dolores", "Huerfano", "Kiowa", "Lincoln", "Ouray",
           "San Juan", "Sedgwick", "Teller", "Washington"],
}


def listed_entries() -> list[tuple[str, str, str, bool, str]]:
    """(platform, ST, county-ish name, configured, note) for every list row."""
    out = []
    for platform in ("tyler", "eagleweb", "countyfusion", "landex",
                     "idocmarket", "cott", "nebraska", "acclaim", "landmark", "delta", "logan", "bis", "alaska",
                     "helion", "cogov"):
        for r in _read(f"{platform}_list.csv"):
            note = r.get("Notes", "")
            configured = bool(r.get("Document Type"))
            if platform == "countyfusion" and "town-level" in note:
                configured = False
            if platform == "landex" and "_oc" in note.lower().replace("/", "_"):
                configured = False
            out.append((platform, r["State"], r["County"], configured, note))
    for r in _read("publicsearch_list.csv"):
        host = r.get("Domains", "")
        m = re.match(r"(?:https?://)?([a-z0-9-]+)\.([a-z]{2})\.publicsearch\.us", host)
        if m:
            out.append(("publicsearch", m.group(2).upper(), m.group(1),
                        bool(r.get("Document Type")),
                        "paid -- skipped by default" if r.get("Paid") else ""))
    for r in _read("ava_list.csv"):
        m = re.search(r"ava\.fidlar\.com/([A-Z]{2})([A-Za-z]+)/", r.get("Portal", ""))
        if m:
            out.append(("ava", m.group(1), m.group(2),
                        bool(r.get("Document Type")), r.get("Notes", "")))
    # okcr_collect has no list CSV: it serves every OK county whose portal in
    # the vendor directory is okcountyrecords.com. Ready to run (needs the
    # user's API key), so configured.
    for r in _read_path(HERE / "reference" / "vendor_directories" / "other_vendor_portals.csv"):
        if r.get("state") == "OK" and "okcountyrecords.com" in r.get("url", ""):
            name = re.sub(r"\s+County$", "", r.get("county", "")).strip()
            out.append(("okcr", "OK", name, True, "okcr_collect.py (API key needed)"))
    # tcr_collect has no list CSV: the site itself lists its 17 counties.
    for st, names in TCR_COUNTIES.items():
        for name in names:
            out.append(("tcr", st, name, True, "tcr_collect.py"))
    out.append(("custom", "MA", "Barnstable", True, "alis_collect.py"))
    out.append(("custom", "PA", "Chester", True, "pa_chester_scraper.py"))
    out.append(("custom", "TX", "Harris", True, "harris_collect.py"))
    return out


# --------------------------------------------------------------------------
# how much has been walked
# --------------------------------------------------------------------------

def _rows(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    except (pd.errors.EmptyDataError, pd.errors.ParserError):
        return pd.DataFrame()


def ava_share(directory: Path, index: pd.DataFrame) -> tuple[float, str] | None:
    s = _rows(directory / "searches.csv")
    if s.empty:
        return None
    indexed = index.doc_type.value_counts() if not index.empty else pd.Series(dtype=int)
    got = want = 0
    for doc_type, g in s.groupby("doc_type"):
        totals = pd.to_numeric(g.reported_total, errors="coerce").dropna()
        n = int(indexed.get(doc_type, 0))
        results = pd.to_numeric(g.results, errors="coerce").fillna(0)
        # A search that returned some rows, with nowhere left to continue, is
        # the end of the chain. A 0-row search is not: Linn's chain "ended" on
        # an empty answer while the portal still reported ~9,400 older matches.
        ended = ((g.continue_from == "") & (g.continue_to == "") & (results > 0)).any()
        total = n if ended else int(totals.max()) if len(totals) else 0
        if not total:
            continue
        got += min(n, total)
        want += total
    if not want:
        return None
    return got / want, f"ava: {got:,} of {want:,} matching documents indexed"


def landex_shares() -> dict[str, tuple[float, str]]:
    if not LANDEX_SCRAPE.exists():
        return {}
    df = pd.read_csv(LANDEX_SCRAPE, dtype=str, usecols=["Query County", "Query Start"],
                     keep_default_na=False)
    per = df.groupby(["Query County", "Query Start"]).size()
    out = {}
    for county, months in per.groupby(level=0):
        read = int(((months > 0) & (months < LANDEX_PAGE)).sum())
        # CRAWFORD-RD/RW -> crawfordrdrw, the same key as dir PA_crawford_rd_rw.
        out[squash_name(county)] = (
            read / LANDEX_MONTHS,
            f"landex: {read} of {LANDEX_MONTHS} months 2000-2025 read in full")
    return out


# Collectors that halve a window on overflow, so a big index is not a cap.
UNCAPPED = {"idocmarket", "cott", "nebraska", "recordhub", "acclaim", "landmark",
            "landmark_capture", "va_sra", "okcr", "delta", "tcr", "logan", "bis",
            "alaska", "doxpop", "helion", "cogov"}
# One-off scripts that page through every result (no row cap either).
UNCAPPED_TOOLS = {"harris_collect"}


# Counties flagged no_automation in utilities/us_counties_master.csv (their
# portal's robots.txt or terms rule out automated collection) are drawn black
# on both maps -- unless a collector that can run also covers the county.
MASTER = paths.PROJECT_ROOT / "utilities" / "us_counties_master.csv"


def no_automation_counties() -> dict[str, str]:
    """fips -> reason, for master-list rows whose review_flag has no_automation."""
    out = {}
    for r in _read_path(MASTER):
        if "no_automation" in r.get("review_flag", "").split("|"):
            note = r.get("notes", "")
            m = re.search(r"no automation: (.*)", note)
            out[r["fips"].zfill(5)] = "no automation: " + (m.group(1) if m else "see master list")
    return out

# runs.jsonl "tool" -> platform, so a county shows up from its rawdata even
# when its collector has no list CSV (va_sra_collect, recordhub_collect, ...).
TOOL_PLATFORM = {
    "tyler_collect": "tyler", "eagleweb_collect": "eagleweb",
    "countyfusion_collect": "countyfusion", "landex_collect": "landex",
    "ava_collect": "ava", "browser_collect": "publicsearch",
    "idocmarket_collect": "idocmarket", "cott_collect": "cott",
    "nebraska_collect": "nebraska", "va_sra_collect": "va_sra",
    "recordhub_collect": "recordhub", "eclerksla_import": "", "avenu_capture": "avenu",
    "acclaim_collect": "acclaim", "landmark_collect": "landmark",
    "landmark_capture": "landmark_capture", "okcr_collect": "okcr",
    "delta_collect": "delta", "tcr_collect": "tcr", "logan_collect": "logan", "bis_collect": "bis",
    "alis_collect": "custom", "harris_collect": "custom",
    "alaska_collect": "alaska", "doxpop_collect": "doxpop",
    "helion_collect": "helion", "cogov_collect": "cogov",
}


def run_log(directory: Path) -> list[dict]:
    out = []
    f = directory / "runs.jsonl"
    if f.exists():
        for line in f.read_text(errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def holder_share(runs: list[dict]) -> tuple[float, str] | None:
    """VA SRA searches by easement holder, not by walking the index: a
    completed pass over every holder name counts as done."""
    va = [r for r in runs if r.get("tool") == "va_sra_collect"]
    if not va:
        return None
    if any(r.get("outcome") == "completed" for r in va):
        last = va[-1]
        return 1.0, f"holder search completed ({last.get('holders', '?')} holders)"
    return 0.0, "holder search not finished"


def span_share(index: pd.DataFrame) -> tuple[float, str, bool]:
    if index.empty or "recorded_date" not in index:
        return 0.0, "no index rows", False
    years = pd.to_datetime(index.recorded_date.str.replace("|", "", regex=False),
                           errors="coerce", format="mixed").dt.year
    hit = set(years.dropna().astype(int)) & set(SPAN_YEARS)
    capped = len(index) >= TRUNCATION_SUSPECT_AT
    if years.isna().all():
        # Walked, but the portal gave no recorded dates (TX_coleman): the
        # share cannot be read off the index, which is not the same as 0%.
        return 0.0, f"{len(index):,} index rows but no recorded dates", True
    lo, hi = (int(years.min()), int(years.max())) if years.notna().any() else (0, 0)
    note = (f"{len(hit)} of {len(SPAN_YEARS)} years 1980-2025 have records; "
            f"index spans {lo}-{hi}")
    if capped:
        note = f"index stops at {len(index):,} rows (cap); " + note
    return len(hit) / len(SPAN_YEARS), note, capped


# --------------------------------------------------------------------------
# assemble
# --------------------------------------------------------------------------

def build() -> pd.DataFrame:
    counties = load_census()
    exact = {c.key: c for c in counties}
    loose = {f"{c.state_abbr}_{squash_name(c.name)}": c for c in counties}

    def find(state: str, name: str) -> County | None:
        return resolve_dir(paths.county_key(state, name), exact, loose)[0]

    rec: dict[str, dict] = {}

    def entry(c: County) -> dict:
        return rec.setdefault(c.fips, dict(
            fips=c.fips, county=c.name, state=c.state_abbr,
            platforms=set(), configured=False, notes=[], dirs=[]))

    for platform, st, name, configured, note in listed_entries():
        c = find(st, name)
        if c is None:
            continue
        e = entry(c)
        e["platforms"].add(platform)
        e["configured"] |= configured

    no_auto = no_automation_counties()
    by_fips = {c.fips: c for c in counties}
    for fips in no_auto:
        if fips in by_fips:
            entry(by_fips[fips])["platforms"].add("blocked")

    landex = landex_shares()
    for directory in sorted(paths.RAWDATA.iterdir()):
        if not directory.is_dir() or "_" not in directory.name:
            continue
        c, _ = resolve_dir(directory.name, exact, loose)
        if c is None:
            continue
        e = entry(c)
        e["dirs"].append(directory)
        for r in run_log(directory):
            plat = TOOL_PLATFORM.get(r.get("tool", ""))
            if plat and plat != "custom":
                e["platforms"].add(plat)

    rows = []
    for e in rec.values():
        # A captcha county done by hand (Clay, FL) is shown on its own, not as
        # "multiple" with the LandmarkWeb list row that could not run it.
        if "landmark_capture" in e["platforms"]:
            e["platforms"].discard("landmark")
        if "blocked" in e["platforms"] and len(e["platforms"]) > 1:
            # Another collector only counts when it is set up to run here
            # (a Document Type) or has already collected; a bare list row
            # for a portal that bans automation does not lift the flag.
            if e["configured"] or e["dirs"]:
                e["platforms"].discard("blocked")
            else:
                e["platforms"] = {"blocked"}
        if e["platforms"] == {"blocked"}:
            rows.append(dict(
                fips=e["fips"], county=e["county"], state=e["state"],
                platform="blocked", platforms="blocked", configured=True,
                rawdata_dirs="; ".join(d.name for d in e["dirs"]), index_rows=0,
                completeness=0.0, method="blocked", capped=False,
                note=no_auto.get(e["fips"], "no automation")))
            continue
        index_rows, best, method, capped, note = 0, None, "", False, ""
        for d in e["dirs"]:
            index = _rows(d / "index.csv")
            index_rows += len(index)
            got = ava_share(d, index)
            held = holder_share(run_log(d))
            if held:
                share, why, m, cap = held[0], held[1], "holders", False
            elif got:
                share, why, m, cap = got[0], got[1], "ava", False
            elif (d.name.startswith("PA_")      # LANDEX is Pennsylvania only
                  and squash_name(d.name.split("_", 1)[1]) in landex):
                share, why = landex[squash_name(d.name.split("_", 1)[1])]
                m, cap = "landex", False
            else:
                share, why, cap = span_share(index)
                m = "span"
                if (e.get("platforms") and set(e["platforms"]) & UNCAPPED
                        or any(r.get("tool") in UNCAPPED_TOOLS for r in run_log(d))):
                    cap = False   # these walkers split windows; no row cap
                    why = re.sub(r"^index stops at [\d,]+ rows \(cap\); ", "", why)
            if best is None or share > best:
                best, method, capped, note = share, m, cap, why
        if not e["dirs"]:
            note = "no rawdata directory yet"
        rows.append(dict(
            fips=e["fips"], county=e["county"], state=e["state"],
            platform=("multiple" if len(e["platforms"]) > 1 else
                      next(iter(e["platforms"]), "custom")),
            platforms="; ".join(sorted(e["platforms"])) or "custom",
            configured=e["configured"] or bool(e["dirs"]),
            rawdata_dirs="; ".join(d.name for d in e["dirs"]),
            index_rows=index_rows,
            completeness=round(best or 0.0, 4),
            method=method or "none",
            capped=capped,
            note=note))
    return pd.DataFrame(rows).sort_values(["state", "county"])


# --------------------------------------------------------------------------
# maps
# --------------------------------------------------------------------------

CATEGORY_COLORS = {
    "PublicSearch (Kofile)": "#2a78d6",
    "Tyler / tylerhost": "#e07b39",
    "CountyFusion (GovOS)": "#7a5bc2",
    "EagleWeb": "#c2468a",
    "LANDEX Webstore (PA)": "#2f9e6e",
    "Fidlar AVA": "#d4a72c",
    "iDocMarket": "#8c564b",
    "Cott eSearch": "#d62728",
    "Nebraska Deeds Online": "#6b8e23",
    "Virginia SRA (holder search)": "#17becf",
    "Cott RecordHub": "#ff9896",
    "Avenu / USLandRecords": "#9467bd",
    "AcclaimWeb (Harris)": "#006d2c",
    "LandmarkWeb (Pioneer)": "#3182bd",
    "LandmarkWeb manual capture": "#9cff00",
    "OKCountyRecords (API)": "#d6616b",
    "Delta Computer Systems": "#636363",
    "theCountyRecorder.com": "#e6550d",
    "Logan Systems (NC)": "#31a354",
    "BIS The Lookup (NC)": "#756bb1",
    "Alaska DNR Recorder": "#4a6fa5",
    "Doxpop (IN)": "#b5651d",
    "Helion Digital Research Room": "#e377c2",
    "CoGov (OK)": "#a0522d",
    "One-off script": "#bcbd22",
    "Multiple collectors": "#1b9aaa",
    "Portal found, not configured": "#c9ced6",
    "No automation": "#000000",
}

BINS = [(0, "0% (has code, nothing fully walked)", "#c4b8a8"),
        (0.0001, "1-24%", "#c6dbef"),
        (0.25, "25-49%", "#6baed6"),
        (0.50, "50-74%", "#2f7fc1"),
        (0.75, "75-99%", "#105a9c"),
        (0.9999, "100%", "#08306b")]
CAPPED = ("Indexed, share unknown (row cap / no dates)", "#e07b39")
BLOCKED = ("No automation", "#000000")


def categorize_code(r) -> str:
    if not r.configured:
        return "Portal found, not configured"
    if r.platform == "multiple":
        return "Multiple collectors"
    return PLATFORM_LABEL[r.platform]


def categorize_share(r) -> str:
    if r.platform == "blocked":
        return BLOCKED[0]
    if r.capped:
        return CAPPED[0]
    label = BINS[0][1]
    for lo, name, _ in BINS:
        if r.completeness >= lo:
            label = name
    return label


def make_maps(df: pd.DataFrame, out: Path) -> None:
    import plotly.graph_objects as go

    geo = json.loads(GEOJSON.read_text())

    def rnd(c):
        return [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], 3), round(c[1], 3)]

    for f in geo["features"]:
        f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])
        f["properties"] = {}
    all_fips = [f["id"] for f in geo["features"]]
    by_fips = {f["id"]: f for f in geo["features"]}

    def subset(fips) -> dict:
        # Each trace carries only its own shapes; the full set once, as the base.
        return {"type": "FeatureCollection",
                "features": [by_fips[x] for x in fips if x in by_fips]}
    df = df.copy()
    df["code_cat"] = df.apply(categorize_code, axis=1)
    df["share_cat"] = df.apply(categorize_share, axis=1)
    df["hover"] = (df.county + ", " + df.state + "<br>collectors: " + df.platforms
                   + "<br>index rows: " + df.index_rows.map("{:,}".format)
                   + "<br>walked: " + (df.completeness * 100).round(0).astype(int).astype(str)
                   + "% (" + df.method + ")<br>" + df.note)

    def figure(cat_col: str, palette: list[tuple[str, str]], title: str):
        fig = go.Figure()
        # Base layer: every county, so the country reads as a whole.
        fig.add_trace(go.Choropleth(
            geojson=geo, locations=all_fips, z=[0] * len(all_fips),
            colorscale=[[0, "#f7f8fa"], [1, "#f7f8fa"]], showscale=False,
            marker_line_color="#dde1e6", marker_line_width=0.2,
            hoverinfo="skip", showlegend=False))
        for name, color in palette:
            sub = df[df[cat_col] == name]
            if sub.empty:
                continue
            fig.add_trace(go.Choropleth(
                geojson=subset(sub.fips), locations=sub.fips, z=[1] * len(sub),
                colorscale=[[0, color], [1, color]], showscale=False,
                marker_line_color="#ffffff", marker_line_width=0.3,
                name=f"{name} ({len(sub)})", showlegend=True,
                text=sub.hover, hovertemplate="%{text}<extra></extra>"))
        fig.update_geos(scope="usa", projection_type="albers usa",
                        showlakes=False, bgcolor="rgba(0,0,0,0)",
                        showsubunits=True, subunitcolor="#9aa3ad", subunitwidth=0.6)
        fig.update_layout(
            title=dict(text=title, x=0.01, font=dict(size=18)),
            # Legend to the right of the map, so it never covers Alaska/Hawaii.
            legend=dict(orientation="v", x=1.01, xanchor="left", y=0.5, yanchor="middle",
                        bgcolor="rgba(255,255,255,0.85)", font=dict(size=12)),
            margin=dict(l=0, r=0, t=50, b=0), height=640,
            font=dict(family="-apple-system, Helvetica, Arial, sans-serif"))
        return fig

    code_palette = [(k, v) for k, v in CATEGORY_COLORS.items()]
    share_palette = [(n, c) for _, n, c in reversed(BINS)] + [CAPPED, BLOCKED]
    fa = figure("code_cat", code_palette,
                f"A. Counties with collector code ({int((df.platform != 'blocked').sum()):,})")
    fb = figure("share_cat", share_palette,
                "B. Share of each county's easement index walked")

    n_cfg = int(df.configured.sum())
    summary = (f"{len(df):,} counties have code; {n_cfg:,} are configured to run; "
               f"{int((df.index_rows > 0).sum()):,} have an index on disk; "
               f"{int((df.completeness >= 0.9999).sum()):,} are fully walked; "
               f"{int(df.capped.sum()):,} have an index whose share cannot be measured (~10,000-row cap or no dates).")
    method = __doc__.split("Map B")[1].split('"""')[0]
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Easement collection coverage by county</title>
<style>body{{font-family:-apple-system,Helvetica,Arial,sans-serif;max-width:1150px;
margin:24px auto;padding:0 16px;color:#1f2328}} pre{{background:#f6f8fa;padding:12px;
font-size:12px;white-space:pre-wrap}} .s{{color:#57606a}}</style></head><body>
<h2>Easement collection coverage by county</h2>
<p class="s">{summary} Hover a county for its numbers.</p>
{fa.to_html(full_html=False, include_plotlyjs=True, config={"scrollZoom": False})}
{fb.to_html(full_html=False, include_plotlyjs=False, config={"scrollZoom": False})}
<h3>How completeness is measured</h3><pre>Map B{method}</pre>
</body></html>"""
    out.write_text(html, encoding="utf-8")

    # Static copies for papers and slides. Needs kaleido (pip install
    # "kaleido==0.2.1", the release that works with plotly 5); skipped without it.
    try:
        import kaleido  # noqa: F401
    except ImportError:
        print("kaleido not installed -- PNGs skipped")
        return
    for fig, name in ((fa, "county_coverage_map_a_code.png"),
                      (fb, "county_coverage_map_b_completeness.png")):
        fig.update_layout(width=1900, height=820, legend=dict(font=dict(size=15)),
                          title=dict(font=dict(size=22)))
        fig.write_image(out.parent / name, scale=2)
        print(f"  wrote {out.parent / name}")


def main() -> int:
    df = build()
    OUTDATA.mkdir(exist_ok=True)
    df.to_csv(OUTDATA / "county_coverage.csv", index=False)
    make_maps(df, OUTDATA / "county_coverage_maps.html")
    print(f"{len(df)} counties -> {OUTDATA / 'county_coverage.csv'}")
    print(df.groupby("method").completeness.describe().round(2).to_string())
    print("capped:", int(df.capped.sum()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
