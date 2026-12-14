# ============================================================
# ARGUS - TELEGRAM GROUP REPORT (BREAKEVEN STATS) v1.2
# Path: crypto/report/TG_GROUP_report.py
#
# ИЗМЕНЕНИЯ v1.2:
#   - Баланс и график считаются ТОЛЬКО через накопление pnl_usd
#     от стартовых $100 на режим (без balance_after / bot_info balance).
#   - Устранён скачок графика при сбросе bot_info.json.
# ============================================================

import os, json, logging, requests, io
from pathlib import Path
from datetime import datetime, timezone
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("crypto.report")

SCRIPT_DIR = Path(__file__).resolve().parent
CRYPTO_ROOT = SCRIPT_DIR.parent
SIGNALS_DIR = CRYPTO_ROOT / "data" / "signals"

BOT_INFO = SIGNALS_DIR / "bot_info.json"
CLOSED_DEALS = SIGNALS_DIR / "closed_deals.json"

BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
CHAT_ID = (os.getenv("TELEGRAM_GROUP_ID") or "-1003946449078").strip()

INIT_BAL = 100.0

def load_json(path, default=None):
    if not path.exists(): return default if default is not None else {}
    try:
        with open(path, "r", encoding="utf-8") as f: return json.load(f)
    except Exception as e:
        log.error(f"Ошибка чтения {path}: {e}")
        return default if default is not None else {}

def send_tg_photo(image_bytes, caption):
    if not BOT_TOKEN or not CHAT_ID: return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    files = {'photo': ('chart.png', image_bytes, 'image/png')}
    data = {'chat_id': CHAT_ID, 'caption': caption, 'parse_mode': 'HTML'}
    r = requests.post(url, data=data, files=files, timeout=30)
    return r.status_code == 200

def _deal_ts(d):
    try:
        return datetime.fromisoformat(d["close_time"])
    except Exception:
        return None

def generate_chart(deals, bot_info):
    fig, ax = plt.subplots(figsize=(10, 5))
    fig.patch.set_facecolor('#1e1e1e')
    ax.set_facecolor('#1e1e1e')

    ax.tick_params(colors='white')
    ax.xaxis.label.set_color('white')
    ax.yaxis.label.set_color('white')
    ax.title.set_color('white')
    ax.grid(color='gray', linestyle='--', linewidth=0.5, alpha=0.5)
    for spine in ax.spines.values(): spine.set_edgecolor('gray')

    valid_deals = [d for d in deals if "close_time" in d and "mode" in d]
    valid_deals.sort(key=lambda x: x["close_time"])

    # Дата старта: из bot_info, иначе из самой ранней сделки
    start_date = None
    for mode in ["intraday", "swing"]:
        s_at = bot_info.get(mode, {}).get("started_at")
        if s_at:
            try:
                dt = datetime.fromisoformat(s_at)
                if start_date is None or dt < start_date: start_date = dt
            except Exception: pass
    if start_date is None and valid_deals:
        t = _deal_ts(valid_deals[0])
        if t: start_date = t

    intraday_dates, intraday_balances = [], []
    swing_dates, swing_balances = [], []

    if start_date:
        intraday_dates.append(start_date)
        intraday_balances.append(INIT_BAL)
        swing_dates.append(start_date)
        swing_balances.append(INIT_BAL)

    bal_intra = INIT_BAL
    bal_swing = INIT_BAL

    for d in valid_deals:
        dt = _deal_ts(d)
        if dt is None: continue
        pnl = float(d.get("pnl_usd", 0) or 0)
        mode = d.get("mode")
        if mode == "intraday":
            bal_intra += pnl
            intraday_dates.append(dt)
            intraday_balances.append(round(bal_intra, 2))
        elif mode == "swing":
            bal_swing += pnl
            swing_dates.append(dt)
            swing_balances.append(round(bal_swing, 2))

    if intraday_dates:
        ax.plot(intraday_dates, intraday_balances, color='#00d2ff', linewidth=2, marker='o', markersize=4, label='INTRADAY')
    if swing_dates:
        ax.plot(swing_dates, swing_balances, color='#00ff87', linewidth=2, marker='o', markersize=4, label='SWING')

    ax.set_title("Динамика баланса", fontsize=14, pad=15)
    ax.set_ylabel("Баланс ($)")
    ax.legend(facecolor='#1e1e1e', edgecolor='gray', labelcolor='white')

    if intraday_dates or swing_dates:
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%d.%m %H:%M'))
        fig.autofmt_xdate()

    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format='png', dpi=150, facecolor=fig.get_facecolor())
    buf.seek(0)
    plt.close(fig)
    return buf.getvalue()

def main():
    log.info("STARTING REPORT GENERATION v1.2")

    bot_info = load_json(BOT_INFO, {})
    deals = load_json(CLOSED_DEALS, [])

    if not isinstance(deals, list):
        return log.error("Нет данных для отчета.")

    now = datetime.now(timezone.utc)
    today_str = now.strftime("%d.%m.%Y")

    today_deals = []
    for d in deals:
        if "close_time" in d:
            try:
                close_date = datetime.fromisoformat(d["close_time"]).date()
                if close_date == now.date():
                    today_deals.append(d)
            except Exception:
                pass

    # --- Подсчет за СЕГОДНЯ ---
    today_total = len(today_deals)
    today_wins = sum(1 for d in today_deals if float(d.get("pnl_usd", 0) or 0) > 0)
    today_losses = sum(1 for d in today_deals if float(d.get("pnl_usd", 0) or 0) < 0)
    today_breakeven = today_total - today_wins - today_losses
    today_pnl = sum(float(d.get("pnl_usd", 0) or 0) for d in today_deals)

    # --- Подсчет ОБЩЕЙ ---
    total_deals = len(deals)
    total_wins = sum(1 for d in deals if float(d.get("pnl_usd", 0) or 0) > 0)
    total_losses = sum(1 for d in deals if float(d.get("pnl_usd", 0) or 0) < 0)
    total_breakeven = total_deals - total_wins - total_losses

    real_total = total_wins + total_losses
    overall_winrate = (total_wins / real_total * 100) if real_total > 0 else 0.0

    # --- Балансы строго через накопление pnl_usd ---
    intra_deals = [d for d in deals if d.get("mode") == "intraday"]
    swing_deals = [d for d in deals if d.get("mode") == "swing"]

    pnl_intra = sum(float(d.get("pnl_usd", 0) or 0) for d in intra_deals)
    pnl_swing = sum(float(d.get("pnl_usd", 0) or 0) for d in swing_deals)

    bal_intra = INIT_BAL + pnl_intra
    bal_swing = INIT_BAL + pnl_swing
    total_bal = bal_intra + bal_swing
    total_pnl = pnl_intra + pnl_swing

    # Дата старта для "ОБЩИЙ ИТОГ (с ...)": по самой ранней сделке, иначе из bot_info
    start_dt = None
    for d in deals:
        t = _deal_ts(d)
        if t and (start_dt is None or t < start_dt):
            start_dt = t
    if start_dt is None:
        for mode in ["intraday", "swing"]:
            s_at = bot_info.get(mode, {}).get("started_at")
            if s_at:
                try:
                    dt = datetime.fromisoformat(s_at)
                    if start_dt is None or dt < start_dt: start_dt = dt
                except Exception: pass
    start_str = start_dt.strftime("%d.%m.%Y") if start_dt else "?"

    pnl_sign_today = "+" if today_pnl >= 0 else ""
    pnl_sign_total = "+" if total_pnl >= 0 else ""

    today_text = f"Сделок: {today_total} ({today_wins} ✅ / {today_losses} ❌"
    if today_breakeven > 0: today_text += f" / {today_breakeven} ⚖️"
    today_text += ")\n"

    if total_breakeven > 0:
        total_text = f"Всего сделок: {total_deals} ({total_wins}✅/{total_losses}❌/{total_breakeven}⚖️) | Винрейт: {overall_winrate:.1f}%"
    else:
        total_text = f"Всего сделок: {total_deals} | Винрейт: {overall_winrate:.1f}%"

    caption = (
        f"🤖 <b>Отчёт торгового бота за {today_str}</b>\n\n"
        f"📊 <b>РЕЗУЛЬТАТ ЗА СЕГОДНЯ:</b>\n"
        f"{today_text}"
        f"PnL за день: <b>{pnl_sign_today}${today_pnl:.2f}</b>\n\n"

        f"⚡ <b>INTRADAY (всего):</b>\n"
        f"Сделок: {len(intra_deals)} | Баланс: <b>${bal_intra:.2f}</b>\n\n"

        f"🌊 <b>SWING (всего):</b>\n"
        f"Сделок: {len(swing_deals)} | Баланс: <b>${bal_swing:.2f}</b>\n\n"

        f"💼 <b>ОБЩИЙ ИТОГ (с {start_str}):</b>\n"
        f"{total_text}\n"
        f"Общий баланс: <b>${total_bal:.2f}</b>\n"
        f"Общий PnL: <b>{pnl_sign_total}${total_pnl:.2f}</b>\n\n"

        f"⚠️ <i>Не является инвестиционной рекомендацией.</i>"
    )

    log.info("Генерация графика...")
    chart_bytes = generate_chart(deals, bot_info)

    log.info("Отправка в Telegram...")
    if send_tg_photo(chart_bytes, caption):
        log.info("✅ Отчет успешно отправлен!")
    else:
        log.error("❌ Ошибка при отправке отчета.")

if __name__ == "__main__":
    main()