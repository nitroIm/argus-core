"""
Топ-100 CoinMarketCap (без стейблкоинов и обёрток):
5 зелёных шариков сверху (рост) + 5 красных снизу (падение).
Внутри шарика: тикер, изменение за 24ч, цена.

После генерации PNG отправляет картинку в стену группы ВК (без текста).
"""

import logging
import os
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

# ---------- пути ----------
REPORT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = REPORT_DIR.parent

OUT_PATH = REPORT_DIR / "top_alt.png"
LOG_PATH = REPORT_DIR / "top_alt.log"

# ---------- настройки ----------
CMC_URL = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
VK_API_URL = "https://api.vk.com/method/"
VK_API_VERSION = "5.199"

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

# Убираем только стейблкоины/фиат и обёртки/стейкинг.
# BTC и ETH остаются в общем Топ-100.
EXCLUDE_SYMBOLS = {
    # стейблкоины и фиат
    "USDT", "USDC", "USDE", "DAI", "FDUSD", "TUSD", "USDS", "BUSD",
    "PYUSD", "GUSD", "FRAX", "USDP", "USTC", "EURC", "EUR", "GBP",
    # обёртки / стейкинг / токенизированные активы
    "WBTC", "WETH", "STETH", "WSTETH", "WBETH", "CBBTC", "BTCB",
    "RETH", "CBETH", "WBNB", "WSOL", "XAUT", "PAXG",
}


# ---------- окружение ----------
def load_dotenv() -> None:
    """Опциональная подгрузка .env для локального запуска."""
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
    for item in data:
        sym = (item.get("symbol") or "").upper()
        if not sym or sym in EXCLUDE_SYMBOLS:
            continue

        quote = (item.get("quote") or {}).get("USD") or {}
        price = quote.get("price")
        change = quote.get("percent_change_24h")
        if price is None or change is None:
            continue

        coins.append({
            "symbol": sym,
            "name": item.get("name") or sym,
            "price": float(price),
            "change": float(change),
        })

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
    return f"{v:+.1f}%"


def symbol_fontsize(sym: str) -> float:
    n = len(sym)
    if n <= 3:
        return 15.0
    if n == 4:
        return 13.5
    if n == 5:
        return 12.0
    if n == 6:
        return 10.5
    return 9.5


def price_fontsize(price_str: str) -> float:
    n = len(price_str)
    if n <= 6:
        return 10.5
    if n <= 8:
        return 9.5
    if n <= 10:
        return 8.5
    return 7.8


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
        0.25, 6.12, "Топ-100 альткоинов: рост и падение за 24 часа",
        color=TEXT_COLOR, fontsize=18, fontweight="bold",
        ha="left", va="center",
    )
    ts = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    ax.text(
        9.75, 6.12, ts,
        color=MUTED_COLOR, fontsize=9.5, ha="right", va="center",
    )

    # Подписи рядов
    ax.text(
        0.25, 5.68, "▲ ЛИДЕРЫ РОСТА",
        color=GREEN, fontsize=11.5, fontweight="bold",
        ha="left", va="center",
    )
    ax.text(
        0.25, 0.32, "▼ ЛИДЕРЫ ПАДЕНИЯ",
        color=RED, fontsize=11.5, fontweight="bold",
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
        # Основной шар
        ax.add_patch(
            Circle(
                (x, y), radius,
                facecolor=fill, edgecolor=edge,
                linewidth=2.5, alpha=0.96, zorder=2,
            )
        )
        # Блик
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
            x, y + radius * 0.38, sym,
            color=TEXT_COLOR,
            fontsize=symbol_fontsize(sym),
            fontweight="bold",
            ha="center", va="center", zorder=3,
        )
        # Процент
        ax.text(
            x, y + radius * 0.02, pct,
            color=TEXT_COLOR,
            fontsize=12.5,
            fontweight="bold",
            ha="center", va="center", zorder=3,
        )
        # Цена
        ax.text(
            x, y - radius * 0.36, price,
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
def send_to_vk(
    image_path: Path,
    token: str,
    group_id: str,
    api_version: str = VK_API_VERSION,
) -> dict:
    group_id_int = int(str(group_id).strip())

    # 1) Получаем сервер загрузки
    r = requests.get(
        f"{VK_API_URL}photos.getWallUploadServer",
        params={
            "group_id": group_id_int,
            "access_token": token,
            "v": api_version,
        },
        timeout=REQUEST_TIMEOUT,
    )
    r.raise_for_status()
    payload = r.json()
    if "error" in payload:
        raise RuntimeError(f"VK getWallUploadServer error: {payload['error']}")

    upload_url = payload["response"]["upload_url"]

    # 2) Загружаем файл
    with image_path.open("rb") as f:
        up_resp = requests.post(
            upload_url,
            files={"photo": f},
            timeout=REQUEST_TIMEOUT * 2,
        )
    up_resp.raise_for_status()
    up_json = up_resp.json()

    if not up_json.get("photo") or up_json["photo"] in ("[]", "null"):
        raise RuntimeError(f"VK upload failed: {up_json}")

    # 3) Сохраняем фото на стене
    save = requests.get(
        f"{VK_API_URL}photos.saveWallPhoto",
        params={
            "group_id": group_id_int,
            "photo": up_json["photo"],
            "server": up_json["server"],
            "hash": up_json["hash"],
            "access_token": token,
            "v": api_version,
        },
        timeout=REQUEST_TIMEOUT,
    )
    save.raise_for_status()
    save_json = save.json()
    if "error" in save_json:
        raise RuntimeError(f"VK saveWallPhoto error: {save_json['error']}")

    saved = save_json["response"][0]
    owner_id = saved["owner_id"]
    photo_id = saved["id"]

    # 4) Публикуем пост в группу (только фото, без текста)
    post = requests.get(
        f"{VK_API_URL}wall.post",
        params={
            "owner_id": -abs(group_id_int),
            "from_group": 1,
            "attachments": f"photo{owner_id}_{photo_id}",
            "access_token": token,
            "v": api_version,
        },
        timeout=REQUEST_TIMEOUT,
    )
    post.raise_for_status()
    post_json = post.json()
    if "error" in post_json:
        raise RuntimeError(f"VK wall.post error: {post_json['error']}")

    logging.info(
        "Отправлено в ВК: group=%s, photo=%s_%s, post_id=%s",
        group_id_int,
        owner_id,
        photo_id,
        post_json.get("response", {}).get("post_id"),
    )
    return post_json["response"]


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

        vk_token = os.getenv("VK_TOKEN")
        vk_group_id = os.getenv("VK_GROUP_ID")
        if not vk_token or not vk_group_id:
            raise RuntimeError("Не заданы VK_TOKEN или VK_GROUP_ID")

        send_to_vk(path, vk_token, vk_group_id)
        return 0
    except Exception as exc:
        logging.exception("Ошибка: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())