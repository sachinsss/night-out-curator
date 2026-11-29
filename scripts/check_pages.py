"""Explain why venue websites yield no diet or price evidence (no LLM calls, nothing saved).

Usage: python3 scripts/check_pages.py [scenario.json]   (default examples/test1.json; needs GOOGLE_MAPS_API_KEY in .env)
Takes the venues a live run would shortlist, fetches each website with the app's own fetcher, and reports per venue
whether the page looks JavaScript-rendered, blocked, or simply lacks the information.
"""
import json
import pathlib
import re
import sys
import urllib.error
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
from google_maps import google_discovery
from multi_agent import MAX_PAGE_BYTES, EvidenceStore, PageText, complete_shortlist, menu_links
from eval.itinerary import requested_types

MENU_PLATFORMS = ("toasttab", "order.online", "doordash", "ubereats", "grubhub", "chownow", "popmenu", "getsauce",
                  "square.site", "squareup", "clover.com", "menufy", "slice", "opentable", "resy", "tock", "yelp.com",
                  "facebook.com", "instagram.com", "linktr.ee", "wixsite", "wix.com")


def main():
    scenario = json.loads((ROOT / (sys.argv[1] if len(sys.argv) > 1 else "examples/test1.json")).read_text())
    constraints = scenario["constraints"]
    result = google_discovery(requested_types(constraints), constraints["area"]["lat"], constraints["area"]["lon"],
                              constraints.get("radius_m", 5000), constraints.get("candidate_limit", 60), constraints.get("cuisine", ""),
                              vegan=bool(constraints.get("vegan_required")))
    chosen = complete_shortlist(set(), result["venues"], constraints)
    store = EvidenceStore(live=True)
    store.register_sources(result["venues"])
    print(f"{len(result['venues'])} candidates, checking {len(chosen)} shortlisted venues\n")
    tally = {}
    for venue in result["venues"]:
        if venue["id"] not in chosen:
            continue
        url = venue.get("website")
        row = {"name": venue["name"], "kind": venue.get("category"), "diet_hit": bool(venue.get("diet_search_hit")), "url": url}
        if not url:
            row["why"] = "no website listed"
        else:
            try:
                html = store.read_site_page(url)
                parser = PageText()
                parser.feed(html)
                visible = " ".join(parser.parts)
                lower_html = html.lower()
                scripts = lower_html.count("<script")
                hosts = sorted({h for h in MENU_PLATFORMS if h in lower_html})
                menus = menu_links(url, parser.links)
                row.update(html_bytes=len(html), visible_chars=len(visible), scripts=scripts, json_ld="ld+json" in lower_html,
                           vegan_in_visible=len(re.findall("vegan", visible, re.I)), vegan_anywhere_in_html=len(re.findall("vegan", html, re.I)),
                           dollar_in_visible=len(re.findall(r"\$\s?\d", visible)), menu_links=len(menus), platforms=hosts)
                page = store.fetch_webpage(url)  # the app's own path: follows up to two menu pages
                row.update(capped=len(html.encode("utf-8", errors="replace")) >= MAX_PAGE_BYTES, pages_read=page["pages_read"],
                           text_chars=len(page["text"]), mentions=page["mentions"])
                if page["mentions"].get("vegan"):
                    row["why"] = "vegan mentioned across the pages the app reads (extractable)"
                elif row["vegan_in_visible"]:
                    row["why"] = "vegan mentioned in visible text (extractable)"
                elif row["vegan_anywhere_in_html"]:
                    row["why"] = "vegan appears only in page scripts/data (hidden from plain text extraction)"
                elif row["visible_chars"] < 700 and scripts >= 5:
                    row["why"] = "looks JavaScript-rendered (little text, many scripts)"
                elif row["visible_chars"] < 700:
                    row["why"] = "very little text on the page"
                elif menus:
                    row["why"] = "no vegan mention on page; menu links exist"
                else:
                    row["why"] = "page has text but no vegan mention and no menu link"
            except urllib.error.HTTPError as error:
                row["why"] = f"blocked or error: HTTP {error.code}"
            except Exception as error:
                row["why"] = f"fetch failed: {type(error).__name__}"
        tally[row["why"]] = tally.get(row["why"], 0) + 1
        print(json.dumps(row, ensure_ascii=False))
    print("\nSummary:")
    for why, count in sorted(tally.items(), key=lambda item: -item[1]):
        print(f"  {count:2d}  {why}")


if __name__ == "__main__":
    main()
