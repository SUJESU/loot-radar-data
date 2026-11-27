import json
import re
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright

DEALS_URL = "https://store.playstation.com/en-in/category/3f772501-f6f8-49b7-abac-874a88ca4897/1"

def parse_inr(text: str) -> float:
    if not text:
        return 0.0
    cleaned = re.sub(r"[^0-9.]", "", text)
    try:
        return float(cleaned)
    except ValueError:
        return 0.0

def extract_from_graphql_payload(payload, deals_map):
    """Recursively scan Sony GraphQL responses for Product objects."""
    if isinstance(payload, dict):
        if payload.get("__typename") == "Product" and payload.get("name") and isinstance(payload.get("price"), dict):
            name = str(payload["name"]).strip()
            pid = str(payload.get("id", "")).strip()
            price = payload["price"]
            disc = parse_inr(str(price.get("discountedPrice", "")))
            base = parse_inr(str(price.get("basePrice", "")))
            pct_str = str(price.get("discountText", ""))
            pct_match = re.search(r"(\d+)", pct_str)
            pct = float(pct_match.group(1)) if pct_match else (
                round(((base - disc) / base) * 100, 1) if base > disc > 0 else 0.0
            )

            thumb = ""
            for m in payload.get("media", []) or []:
                if isinstance(m, dict) and m.get("url"):
                    thumb = str(m["url"])
                    if m.get("role") in ("MASTER", "GAMEHUB_COVER_ART"):
                        break

            if name and disc > 0 and name not in deals_map:
                deals_map[name] = {
                    "title": name,
                    "currentPriceInr": disc,
                    "regularPriceInr": base if base > disc else disc,
                    "savingsPercent": pct,
                    "dealUrl": f"https://store.playstation.com/en-in/product/{pid}" if pid else DEALS_URL,
                    "thumbUrl": thumb if thumb.startswith("https://") else "",
                }
        for v in payload.values():
            extract_from_graphql_payload(v, deals_map)
    elif isinstance(payload, list):
        for item in payload:
            extract_from_graphql_payload(item, deals_map)

def main():
    deals_map = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="en-IN",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        )
        page = context.new_page()

        def handle_response(response):
            if "web.np.playstation.com/api/graphql" in response.url and response.status == 200:
                try:
                    data = response.json()
                    extract_from_graphql_payload(data, deals_map)
                except Exception:
                    pass

        page.on("response", handle_response)

        print(f"Opening {DEALS_URL} ...")
        page.goto(DEALS_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)

        # Scroll down once to load more deals & images
        page.mouse.wheel(0, 2500)
        page.wait_for_timeout(4000)

        # Fallback: DOM scraping if GraphQL interception returned 0
        if not deals_map:
            print("GraphQL returned 0, trying DOM extraction...")
            cards = page.query_selector_all('a[href*="/en-in/product/"], a[href*="/en-in/concept/"]')
            for card in cards[:40]:
                href = card.get_attribute("href") or ""
                text = (card.inner_text() or "").strip()
                lines = [l.strip() for l in text.splitlines() if l.strip()]
                if len(lines) < 2:
                    continue

                prices = re.findall(r"(?:Rs\.?|₹)\s*([0-9,]+(?:\.\d+)?)", text)
                if not prices:
                    continue

                nums = [parse_inr(x) for x in prices if parse_inr(x) > 0]
                if not nums:
                    continue

                disc = min(nums)
                base = max(nums)
                pct = round(((base - disc) / base) * 100, 1) if base > disc else 0.0
                title = lines[0]

                img_el = card.query_selector("img")
                thumb = img_el.get_attribute("src") if img_el else ""

                if title not in deals_map:
                    deals_map[title] = {
                        "title": title,
                        "currentPriceInr": disc,
                        "regularPriceInr": base,
                        "savingsPercent": pct,
                        "dealUrl": f"https://store.playstation.com{href}" if href.startswith("/") else href,
                        "thumbUrl": thumb if (thumb and thumb.startswith("https://")) else "",
                    }

        browser.close()

    deals_list = list(deals_map.values())[:40]
    output = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "region": "IN",
        "currency": "INR",
        "count": len(deals_list),
        "deals": deals_list,
    }

    with open("ps5_deals.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"Saved {len(deals_list)} PS5 India deals to ps5_deals.json")

if __name__ == "__main__":
    main()
