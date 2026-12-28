import io
import logging
import os
import random
import string
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle
from PIL import Image

# ---------- пути ----------
REPORT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = REPORT_DIR.parent

OUT_PATH = REPORT_DIR / "top_alt.png"
LOG_PATH = REPORT_DIR / "top_alt.log"

# ---------- настройки ----------
CMC_URL = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
TOP_LIMIT = 100
TOP_N = 5

REQUEST_TIMEOUT = 20
REQUEST_RETRIES = 3
RETRY_DELAY = 3

BG_COLOR = "#131722"
TEXT_COLOR = "#ffffff"
MUTED_COLOR = "#8b98a5"
GREEN = "#26a69a"
GREEN_EDGE = "#1b7f6b"
GREEN_HIGHLIGHT = "#55d6be"
RED = "#ef5350"
RED_EDGE = "#b83b36"
RED_HIGHLIGHT = "#ff8a80"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

# Убираем стейблкоины/фиат и обёртки/стейкинг.
# BTC и ETH остаются в общем Топ-100.
EXCLUDE_SYMBOLS = {
    # стейблкоины и фиат
    "USDT", "USDC", "USDE", "DAI", "FDUSD", "TUSD", "USDS", "BUSD",
    "PYUSD", "GUSD", "FRAX", "USDP", "USTC", "EURC", "EUR", "GBP",
    "USD1", "RLUSD", "USDG", "USDD", "USDF", "USDB", "AUSD", "XUSD",
    "ZUSD", "HUSD", "LUSD", "SUSD", "CUSD", "DOLA", "GHO", "MIM",
    "CRVUSD", "ALUSD", "USDY", "USYC", "EURS", "AUD", "JPY", "CHF",
    # обёртки / стейкинг / токенизированные активы
    "WBTC", "WETH", "STETH", "WSTETH", "WBETH", "CBBTC", "BTCB",
    "RETH", "CBETH", "WBNB", "WSOL", "XAUT", "PAXG", "WAVAX", "WTRX",
}

STRICT_EXCLUDE_TAGS = {
    "stablecoin",
    "fiat-backed-stablecoin",
    "asset-backed-stablecoin",
    "algorithmic-stablecoin",
    "crypto-backed-stablecoin",
    "wrapped-tokens",
    "liquid-staking-derivatives",
    "bridged-tokens",
    "tokenized-gold",
    "tokenized-fiat",
}

STABLE_NAME_KEYWORDS = (
    "STABLECOIN", "DOLLAR", "TETHER", "USDC", "USDT", "FIAT", "EURO",
)


# ---------- окружение ----------
def load_dotenv() -> None:
    candidates = [
        PROJECT_ROOT / ".env",
        REPORT_DIR / ".env",
        Path.cwd() / ".env",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        except Exception as exc:
            logging.warning("Не удалось прочитать %s: %s", path, exc)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
        ],
        force=True,
    )


# ---------- фильтрация ----------
def is_excluded_coin(
    item: dict,
    sym: str,
    name: str,
    price: float,
    change: float,
) -> bool:
    if sym in EXCLUDE_SYMBOLS:
        return True

    name_u = (name or "").upper()
    tags = {str(t).strip().lower() for t in (item.get("tags") or [])}

    # 1. Теги CMC
    if tags & STRICT_EXCLUDE_TAGS:
        # Защита от протоколов, у которых есть тег stablecoin,
        # но сам токен не является стейблом (например экосистемные токены)
        if "stablecoin" in tags and not (0.70 <= price <= 1.30 or "USD" in sym):
            pass
        else:
            return True

    # 2. Тикер или имя содержат USD / характерные слова
    if "USD" in sym or "USD" in name_u:
        return True
    if any(k in name_u for k in STABLE_NAME_KEYWORDS):
        return True

    # 3. Фиатные тикеры
    if sym in {"EUR", "GBP", "AUD", "JPY", "CHF", "CNY", "RUB"}:
        return True

    # 4. Эвристика: цена около $1 и почти нулевое изменение за 24ч
    if 0.85 <= price <= 1.15 and abs(change) < 0.5:
        return True

    return False


# ---------- данные ----------
def fetch_top_coins(api_key: Optional[str] = None) -> list[dict]:
    api_key = api_key or os.getenv("CMC_API_KEY")
    if not api_key:
        raise RuntimeError("Не задан CMC_API_KEY")

    headers = {
        "X-CMC_PRO_API_KEY": api_key,
        "Accept": "application/json",
    }
    params = {"start": 1, "limit": TOP_LIMIT, "convert": "USD"}

    last_exc: Optional[Exception] = None
    data = []
    for attempt in range(1, REQUEST_RETRIES + 1):
        try:
            resp = requests.get(
                CMC_URL, headers=headers, params=params, timeout=REQUEST_TIMEOUT
            )
            resp.raise_for_status()
            data = resp.json().get("data", [])
            break
        except Exception as exc:
            last_exc = exc
            logging.warning(
                "CMC запрос %d/%d не удался: %s", attempt, REQUEST_RETRIES, exc
            )
            if attempt < REQUEST_RETRIES:
                time.sleep(RETRY_DELAY)
    else:
        raise RuntimeError(f"CMC недоступен после {REQUEST_RETRIES} попыток: {last_exc}")

    coins = []
    excluded_syms = []

    for item in data:
        sym = (item.get("symbol") or "").upper()
        name = item.get("name") or sym
        if not sym:
            continue

        quote = (item.get("quote") or {}).get("USD") or {}
        price = quote.get("price")
        change = quote.get("percent_change_24h")
        if price is None or change is None:
            continue

        price = float(price)
        change = float(change)

        if is_excluded_coin(item, sym, name, price, change):
            excluded_syms.append(sym)
            continue

        coins.append({
            "symbol": sym,
            "name": name,
            "price": price,
            "change": change,
        })

    if excluded_syms:
        logging.info(
            "Исключено из Топ-%d (стейблы/обёртки): %s",
            TOP_LIMIT, ", ".join(excluded_syms),
        )

    if len(coins) < TOP_N * 2:
        raise RuntimeError(f"Слишком мало монет после фильтра: {len(coins)}")

    return coins


def pick_movers(coins: list[dict], top_n: int = TOP_N):
    ordered = sorted(coins, key=lambda x: x["change"], reverse=True)
    gainers = ordered[:top_n]
    losers = ordered[-top_n:][::-1]  # худшие первыми
    return gainers, losers


# ---------- форматирование ----------
def fmt_price(p: float) -> str:
    if p >= 1000:
        return f"${p:,.0f}"
    if p >= 1:
        return f"${p:,.2f}"
    if p >= 0.01:
        return f"${p:.4f}"
    if p >= 0.0001:
        return f"${p:.5f}"
    if p >= 0.00001:
        return f"${p:.6f}"
    return f"${p:.7f}"


def fmt_pct(v: float) -> str:
    if abs(v) < 0.05:
        return "0.0%"
    return f"{v:+.1f}%"


def symbol_fontsize(sym: str) -> float:
    n = len(sym)
    if n <= 3:
        return 24.0
    if n == 4:
        return 21.0
    if n == 5:
        return 19.0
    if n == 6:
        return 16.5
    return 14.5


def pct_fontsize(pct_str: str) -> float:
    n = len(pct_str)
    if n <= 5:
        return 20.0
    if n <= 6:
        return 19.0
    return 17.5


def price_fontsize(price_str: str) -> float:
    n = len(price_str)
    if n <= 6:
        return 15.0
    if n <= 8:
        return 14.0
    if n <= 10:
        return 12.5
    return 11.0


# ---------- рендер ----------
def render_top_movers(
    gainers: list[dict],
    losers: list[dict],
    out_path: Path = OUT_PATH,
) -> Path:
    fig, ax = plt.subplots(figsize=(14, 8.2), facecolor=BG_COLOR)
    ax.set_facecolor(BG_COLOR)

    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6.4)
    ax.set_aspect("equal")
    ax.axis("off")

    xs = [1.0 + i * 2.0 for i in range(5)]
    y_top = 4.55
    y_bottom = 1.45

    # Заголовок
    ax.text(
        0.25, 6.10, "Топ-100 альткоинов: рост и падение за 24 часа",
        color=TEXT_COLOR, fontsize=24, fontweight="bold",
        ha="left", va="center",
    )
    ts = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    ax.text(
        9.75, 6.10, ts,
        color=MUTED_COLOR, fontsize=11.5, ha="right", va="center",
    )

    # Подписи рядов
    ax.text(
        0.25, 5.66, "▲ ЛИДЕРЫ РОСТА",
        color=GREEN, fontsize=16, fontweight="bold",
        ha="left", va="center",
    )
    ax.text(
        0.25, 0.30, "▼ ЛИДЕРЫ ПАДЕНИЯ",
        color=RED, fontsize=16, fontweight="bold",
        ha="left", va="center",
    )

    # Разделитель
    ax.plot(
        [0.3, 9.7], [3.0, 3.0],
        color="#243041", lw=1, ls="--", alpha=0.6,
    )

    def draw_ball(
        x: float,
        y: float,
        radius: float,
        fill: str,
        edge: str,
        highlight: str,
        sym: str,
        pct: str,
        price: str,
    ) -> None:
        ax.add_patch(
            Circle(
                (x, y), radius,
                facecolor=fill, edgecolor=edge,
                linewidth=2.5, alpha=0.96, zorder=2,
            )
        )
        ax.add_patch(
            Circle(
                (x - radius * 0.30, y + radius * 0.32),
                radius * 0.22,
                facecolor=highlight, edgecolor="none",
                alpha=0.35, zorder=2.5,
            )
        )

        # Тикер
        ax.text(
            x, y + radius * 0.40, sym,
            color=TEXT_COLOR,
            fontsize=symbol_fontsize(sym),
            fontweight="bold",
            ha="center", va="center", zorder=3,
        )
        # Процент
        ax.text(
            x, y + radius * 0.02, pct,
            color=TEXT_COLOR,
            fontsize=pct_fontsize(pct),
            fontweight="bold",
            ha="center", va="center", zorder=3,
        )
        # Цена
        ax.text(
            x, y - radius * 0.38, price,
            color="#e6edf3",
            fontsize=price_fontsize(price),
            ha="center", va="center", zorder=3,
        )

    def draw_row(
        items: list[dict],
        y: float,
        fill: str,
        edge: str,
        highlight: str,
    ) -> None:
        if not items:
            return
        max_abs = max(abs(c["change"]) for c in items) or 1.0
        base_r = 0.84

        for x, coin in zip(xs, items):
            ratio = abs(coin["change"]) / max_abs
            r = base_r + 0.05 * ratio

            draw_ball(
                x=x,
                y=y,
                radius=r,
                fill=fill,
                edge=edge,
                highlight=highlight,
                sym=coin["symbol"],
                pct=fmt_pct(coin["change"]),
                price=fmt_price(coin["price"]),
            )

    draw_row(gainers, y_top, GREEN, GREEN_EDGE, GREEN_HIGHLIGHT)
    draw_row(losers, y_bottom, RED, RED_EDGE, RED_HIGHLIGHT)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    plt.savefig(
        out_path, dpi=160,
        facecolor=fig.get_facecolor(),
        bbox_inches="tight", pad_inches=0.15,
    )
    plt.close(fig)
    return out_path


# ---------- VK ----------
def prepare_jpeg_buf(image_path: Path) -> io.BytesIO:
    img = Image.open(image_path).convert("RGB")
    max_width = 1080
    if img.width > max_width:
        ratio = max_width / img.width
        new_size = (max_width, int(img.height * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    out_buf = io.BytesIO()
    img.save(out_buf, format="JPEG", quality=88)
    out_buf.seek(0)
    return out_buf


def upload_photo_to_vk(photo_buf: io.BytesIO) -> Optional[str]:
    vk_token = (os.getenv("VK_TOKEN") or "").strip()
    vk_group_id = (os.getenv("VK_GROUP_ID") or "").strip()

    logging.info(">>> VK UPLOAD START")
    if not vk_token or not vk_group_id:
        logging.error(">>> VK ERROR: Empty VK_TOKEN or VK_GROUP_ID")
        return None

    gid = vk_group_id.replace("-", "")
    img_data = photo_buf.getvalue()
    logging.info(">>> VK: Image size = %d bytes", len(img_data))

    attempts = [
        {"ua": HEADERS["User-Agent"], "v": "5.199"},
        {"ua": HEADERS["User-Agent"], "v": "5.131"},
        {
            "ua": (
                "VKAndroidApp/7.14-14800 (Android 13; SDK 33; arm64-v8a; "
                "Google Pixel 7; ru; 1080x2400)"
            ),
            "v": "5.199",
        },
    ]

    for attempt_idx, cfg in enumerate(attempts, 1):
        try:
            logging.info(
                ">>> VK: Attempt %d/%d (v=%s, UA=%s...)",
                attempt_idx, len(attempts), cfg["v"], cfg["ua"][:30],
            )

            url = "https://api.vk.com/method/photos.getWallUploadServer"
            r = requests.post(
                url,
                data={"group_id": gid, "access_token": vk_token, "v": cfg["v"]},
                headers=HEADERS,
                timeout=20,
            )

            if r.status_code != 200:
                logging.error("HTTP %s: %s", r.status_code, r.text[:100])
                continue
            r_data = r.json()
            if "error" in r_data:
                logging.error("API ERROR: %s", r_data["error"])
                continue

            upload_url = r_data["response"]["upload_url"]
            fname = "".join(
                random.choices(string.ascii_lowercase + string.digits, k=8)
            ) + ".jpg"

            logging.info(">>> VK: Uploading file as %s...", fname)
            upload_headers = {"User-Agent": cfg["ua"], "Accept": "*/*"}
            r = requests.post(
                upload_url,
                files={"photo": (fname, img_data, "image/jpeg")},
                headers=upload_headers,
                timeout=30,
            )

            if r.status_code != 200:
                logging.error("UPLOAD HTTP %s: %s", r.status_code, r.text[:100])
                continue
            r_upload = r.json()

            if not r_upload.get("photo"):
                logging.error("UPLOAD EMPTY PHOTO. Response: %s", r_upload)
                time.sleep(2)
                continue

            logging.info(">>> VK: Saving photo...")
            url = "https://api.vk.com/method/photos.saveWallPhoto"
            params = {
                "group_id": gid,
                "photo": r_upload["photo"],
                "server": r_upload["server"],
                "hash": r_upload["hash"],
                "access_token": vk_token,
                "v": cfg["v"],
            }
            res = requests.post(url, data=params, headers=HEADERS, timeout=20)

            if res.status_code != 200:
                logging.error("SAVE HTTP %s: %s", res.status_code, res.text[:100])
                continue
            res_data = res.json()
            if "error" in res_data:
                logging.error("SAVE API ERROR: %s", res_data["error"])
                continue

            saved = res_data["response"][0]
            attach = f"photo{saved['owner_id']}_{saved['id']}"
            logging.info(">>> VK SUCCESS: %s", attach)
            return attach

        except Exception as e:
            logging.error(">>> VK CRITICAL ERROR attempt %d: %s", attempt_idx, e)
            time.sleep(2)

    logging.error(">>> VK UPLOAD FAILED after all attempts.")
    return None


def send_vk_photo_only(photo_attachment: str) -> bool:
    vk_token = (os.getenv("VK_TOKEN") or "").strip()
    vk_group_id = (os.getenv("VK_GROUP_ID") or "").strip()
    if not vk_token or not vk_group_id or not photo_attachment:
        return False

    try:
        gid = vk_group_id.strip()
        owner_id = gid if gid.startswith("-") else "-" + gid
        url = "https://api.vk.com/method/wall.post"
        params = {
            "owner_id": owner_id,
            "from_group": 1,
            "attachments": photo_attachment,
            "access_token": vk_token,
            "v": "5.199",
        }
        r = requests.post(url, data=params, headers=HEADERS, timeout=30)
        ok = "error" not in r.json()
        if not ok:
            logging.error("VK wall.post error: %s", r.text[:200])
        return ok
    except Exception as e:
        logging.error("VK Wall Post Error: %s", e)
        return False


# ---------- точка входа ----------
def generate_top_alt_report(out_path: Path = OUT_PATH) -> Path:
    coins = fetch_top_coins()
    gainers, losers = pick_movers(coins, TOP_N)
    logging.info(
        "Рост: %s | Падение: %s",
        ", ".join(f"{c['symbol']} {c['change']:+.1f}%" for c in gainers),
        ", ".join(f"{c['symbol']} {c['change']:+.1f}%" for c in losers),
    )
    return render_top_movers(gainers, losers, out_path)


def main() -> int:
    load_dotenv()
    setup_logging()
    try:
        path = generate_top_alt_report()

        photo_buf = prepare_jpeg_buf(path)
        photo_att = upload_photo_to_vk(photo_buf)

        if not photo_att:
            logging.warning("Не удалось загрузить фото в VK.")
            return 1

        if send_vk_photo_only(photo_att):
            logging.info("Пост с картинкой отправлен в ВК.")
            return 0
        else:
            logging.error("Не удалось опубликовать пост в ВК.")
            return 1
    except Exception as exc:
        logging.exception("Ошибка: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())