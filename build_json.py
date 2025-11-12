import json
import os
import time
from buff163_unofficial_api import Buff163API
from buff163_unofficial_api.cs_enums import Gun
from buff163_unofficial_api.models import Item

from pathlib import Path
from dotenv import load_dotenv


BASE_DIR = Path(__file__).parent
ENV_PATH = BASE_DIR / ".env"
OUTPUT_FILE = BASE_DIR / "covert_fn_guns.json"

PAGE_SIZE = 80          # Buff max page size
PAGE_DELAY = 0.5        # seconds between pages (polite)
MAX_PAGES_PER_GUN = 20      # safety cap per weapon type

load_dotenv(dotenv_path=ENV_PATH)

# ---- CONFIG ----
BUFF163_COOKIE = os.getenv("BUFF163_COOKIE")
CSFLOAT_API_KEY = os.getenv("CSFLOAT_API_KEY")
PAGE_SIZE = 80          # Buff max page size
PAGE_DELAY = 3        # seconds between pages (polite)
MAX_PAGES_PER_GUN = 20      # safety cap per weapon type


# ---- HELPERS ----
def _norm(s: str | None) -> str:
    return (s or "").strip().lower()


def _get_tag_text(tag) -> str:
    if tag is None:
        return ""
    return _norm(tag.get("localized_name") or tag.get("internal_name"))


def is_covert_fn_gun(item: Item) -> bool:
    """True if rarity=Covert, exterior=Factory New, and not a knife."""
    name = _norm(item.market_hash_name)

    if name.startswith("★"):
        return False

    tags = item.goods_info.info.tags
    rarity = _get_tag_text(tags.get("rarity"))
    exterior = _get_tag_text(tags.get("exterior"))

    return ("covert" in rarity) and (
        "factory new" in exterior or exterior == "fn"
    )


def get_all_covert_fn_gun_goods_ids(api: Buff163API):
    """
    For each Gun enum member (weapon type), page its market,
    collect Covert FN (non-knife) items.
    """
    results: list[dict] = []
    seen_ids: set[int] = set()

    for gun in Gun:
        # Skip placeholder / NONE if present
        if _norm(gun.name) in ("none",):
            continue

        print(f"\n=== Scanning {gun.name} ({gun.value}) ===")
        page = 1

        time.sleep(PAGE_DELAY)

        while page <= MAX_PAGES_PER_GUN:
            print(f"  Fetching page {page}...")
            items = api.get_item_market(category=gun, pageNum=page)

            if not items:
                print("  No items, stopping for this gun.")
                break

            for item in items:
                if is_covert_fn_gun(item):
                    if item.id not in seen_ids:
                        seen_ids.add(item.id)
                        results.append(
                            {
                                "goods_id": item.id,
                                "market_hash_name": item.market_hash_name,
                            }
                        )

            # Last page for this gun: BUFF returns < PAGE_SIZE items
            if len(items) < PAGE_SIZE:
                print("  Last page for this gun.")
                break

            page += 1
            time.sleep(PAGE_DELAY)

    return results


# ---- MAIN ----
if __name__ == "__main__":
    print("Connecting to BUFF...")
    buff = Buff163API(session_cookie=BUFF163_COOKIE, page_size=PAGE_SIZE)

    print("Scanning all guns for Covert Factory New items...")
    covert_fn_guns = get_all_covert_fn_gun_goods_ids(buff)

    print(f"Found {len(covert_fn_guns)} Covert FN guns. Saving to {OUTPUT_FILE} ...")

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(covert_fn_guns, f, indent=2, ensure_ascii=False)

    print("✅ Done!")
