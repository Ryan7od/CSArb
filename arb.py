import os
import asyncio
from typing import Callable, List, Dict, Optional

from buff163_unofficial_api import Buff163API
from csfloat_api.csfloat_client import Client as CSFloatClient

from pathlib import Path 
from dotenv import load_dotenv

# Always load .env next to this file
env_path = Path(__file__).parent / ".env"
load_dotenv(dotenv_path=env_path)


BUFF_COOKIE = os.getenv("BUFF163_COOKIE")
CSFLOAT_API_KEY = os.getenv("CSFLOAT_API_KEY")

if not BUFF_COOKIE:
    raise RuntimeError("BUFF163_COOKIE not set")
if not CSFLOAT_API_KEY:
    raise RuntimeError("CSFLOAT_API_KEY not set")

items = [
    {"goods_id": 123456, "market_hash_name": "AK-47 | Redline (Factory New)"},
    {"goods_id": 234567, "market_hash_name": "M4A1-S | Hot Rod (Factory New)"},
]


def is_covert_factory_new(buff_item) -> bool:
    """
    Determine if a Buff163 Item is Covert + Factory New using its tags.
    """
    try:
        tags = buff_item.goods_info.info.tags
        rarity = tags.get("rarity").get("localized_name")
        exterior = tags.get("exterior").get("localized_name")

        rarity = str(rarity).lower()
        exterior = str(exterior).lower()

        return "covert" in rarity and ("factory new" in exterior or "fn" == exterior) and (not buff_item.market_hash_name.startswith("★"))
    except Exception:
        return False


async def get_csfloat_lowest_usd(
    client: CSFloatClient,
    market_hash_name: str,
    limit: int = 50,
) -> Optional[float]:
    """
    Get lowest CSFloat listing price for a given market_hash_name in USD.
    Assumes csfloat_api's get_all_listings supports market_hash_name filter and returns
    listings with .price in cents.
    """
    # Adjust kwargs based on the actual lib signature if needed.
    data = await client.get_all_listings(
        market_hash_name=market_hash_name,
        sort_by="lowest_price",
        limit=limit,
    )

    listings = data.get("listings") or []
    if not listings:
        return None

    # listings elements are model objects with .price in cents
    first = listings[0]
    price_cents = getattr(first, "price", None)
    if price_cents is None:
        return None

    return price_cents / 100.0  # cents -> USD


async def load_cny_usd_rate(client: CSFloatClient) -> float:
    """
    Use CSFloat exchange rates endpoint (via csfloat_api) to get CNY->USD.
    Fallback to 1 if unavailable (so you can handle externally).
    """
    try:
        rates = await client.get_exchange_rates()
        # You MUST confirm keys via a quick print once. Common patterns:
        # - rates["CNY"] = how many USD per 1 CNY, or inverse.
        # Adjust this logic based on the real response.
        cny_rate = rates.get("CNY")
        if not cny_rate:
            raise KeyError("CNY rate missing")
        return float(cny_rate)
    except Exception:
        # Fallback, but better to fail loudly in production
        return 0.14
    
def get_buff_lowest_cny(buff: Buff163API, goods_id: int) -> float | None:
    """
    Use get_item(goods_id) to fetch SpecificItem and read its current lowest sell price.
    """
    try:
        si = buff.get_item(goods_id)
        price_str = si.sell_min_price
        if not price_str:
            return None
        return float(price_str)
    except Exception:
        return None


async def find_covert_fn_arbs(
    pred: Callable[[float, float], bool],
    max_items: int = 5000,
    page_delay: int = 3,
    page_batch: int = 1
) -> List[Dict]:
    """
    Scan Buff163 for Covert FN items, compare with CSFloat, and return arbitrage candidates.

    pred(csfloat_price_usd, buff_price_usd) -> bool
    """
    buff = Buff163API(session_cookie=BUFF_COOKIE, page_size=80)

    async with CSFloatClient(api_key=CSFLOAT_API_KEY) as csf:
        cny_to_usd = await load_cny_usd_rate(csf)
        results = []

        count = 0
        page_size = buff._page_size  # 80 if you set it so
        items_seen = 0
        # Iterate over Buff items
        for item in buff.get_featured_market_paged(max_amt=max_items):
            items_seen += 1

            # Sleep every (page_batch) pages worth of items
            if items_seen % (page_size * page_batch) == 0:
                approx_pages = items_seen // page_size
                print(
                    f"Processed ~{items_seen} items (~{approx_pages} pages); "
                    f"sleeping {page_delay}s to respect BUFF rate limits..."
                )
                await asyncio.sleep(page_delay)

            if not is_covert_factory_new(item):
                continue

            print(item.market_hash_name)

            # Buff lowest listing (CNY)
            try:
                buff_price_cny = float(item.sell_min_price)
            except (TypeError, ValueError):
                continue

            buff_price_usd = round(buff_price_cny * cny_to_usd, 2)

            # CSFloat lowest listing (USD)
            csfloat_low_usd = await get_csfloat_lowest_usd(
                csf, item.market_hash_name
            )
            print(buff_price_usd)
            print(csfloat_low_usd)
            if csfloat_low_usd is None:
                continue

            # Apply your predicate
            if pred(csfloat_low_usd, buff_price_usd):
                results.append(
                    {
                        "market_hash_name": item.market_hash_name,
                        "buff_price_cny": buff_price_cny,
                        "buff_price_usd": round(buff_price_usd, 4),
                        "csfloat_price_usd": round(csfloat_low_usd, 4),
                    }
                )

            count += 1
            if count >= max_items:
                break

        return results

async def scan_covert_items_with_lists(
    items: list[dict],
    pred,
    page_delay: float = 0.5,
    batch_size: int = 50,
) -> list[dict]:
    """
    For each item in `items`:
      - get BUFF lowest via get_item(goods_id)
      - get CSFloat lowest via market_hash_name
      - keep if pred(csfloat_usd, buff_usd) is True

    `items` entries must have: goods_id, market_hash_name.
    """

    buff = Buff163API(session_cookie=BUFF_COOKIE, page_size=20)

    async with CSFloatClient(api_key=CSFLOAT_API_KEY) as csf:
        cny_to_usd = await load_cny_usd_rate(csf)
        results: list[dict] = []

        for idx, item in enumerate(items, start=1):
            goods_id = item["goods_id"]
            mh_name = item["market_hash_name"]

            # BUFF lowest (CNY)
            buff_low_cny = get_buff_lowest_cny(buff, goods_id)
            if buff_low_cny is None:
                continue

            buff_low_usd = buff_low_cny * cny_to_usd

            # CSFloat lowest (USD)
            csfloat_low_usd = await get_csfloat_lowest_usd(csf, mh_name)
            if csfloat_low_usd is None:
                continue

            # Apply your predicate
            if pred(csfloat_low_usd, buff_low_usd):
                results.append(
                    {
                        "market_hash_name": mh_name,
                        "goods_id": goods_id,
                        "buff_price_cny": round(buff_low_cny, 2),
                        "buff_price_usd": round(buff_low_usd, 2),
                        "csfloat_price_usd": round(csfloat_low_usd, 2),
                    }
                )

            # Gentle pacing to avoid hammering BUFF/CSFloat
            if idx % batch_size == 0:
                # batch_size lookups done → pause briefly
                await asyncio.sleep(page_delay)

        return results

# Example predicate + runner

def pred(csfloat_price_usd: float, buff_price_usd: float) -> bool:
    buff_price_alipay = buff_price_usd / 0.98
    csfloat_price_cashout = csfloat_price_usd / 0.98
    if buff_price_usd <= 0:
        return False
    return csfloat_price_cashout >= buff_price_alipay * 1.15


if __name__ == "__main__":
    arbitrage_items = asyncio.run(find_covert_fn_arbs(pred))
    for item in arbitrage_items:
        print(
            f"{item['market_hash_name']}: "
            f"BUFF {item['buff_price_cny']} CNY (~${item['buff_price_usd']}), "
            f"CSFloat ~${item['csfloat_price_usd']}"
        )
