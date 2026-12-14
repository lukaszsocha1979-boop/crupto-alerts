"""
Crypto Alerts
Main v1.3
"""

import math
from statistics import median

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from tokens import TOKENS
from market import get_market
from alerts import check_alerts
from news import get_news
from telegram_sender import send_message
from storage import load_storage, save_storage

# Odrzucamy odczyty różniące się ponad 10-krotnie od mediany
# ostatnich 10 próbek. Chroni to historię i alerty przed błędną ceną z DEX.
MAX_PRICE_RATIO = 10.0
BASELINE_SAMPLES = 10


def validate_market(market):
    """Nie pozwala zapisać pustego lub niekompletnego odczytu rynku."""
    if not isinstance(market, dict) or not market:
        raise RuntimeError("DEX Screener nie zwrócił danych rynkowych.")

    missing = sorted(set(TOKENS) - set(market))
    if missing:
        raise RuntimeError(
            "Brak danych dla monitorowanych tokenów: " + ", ".join(missing)
        )

    for symbol in TOKENS:
        data = market[symbol]
        try:
            price = float(data.get("price"))
        except (AttributeError, TypeError, ValueError):
            raise RuntimeError(f"{symbol}: brak prawidłowej ceny.")

        if not math.isfinite(price) or price <= 0:
            raise RuntimeError(f"{symbol}: cena musi być dodatnia i skończona.")


def validate_price_changes(market, storage):
    """Odrzuca skrajne skoki cen względem odpornej mediany historii."""

    for symbol in TOKENS:
        history = storage.get(symbol, {}).get("price_history", [])
        if not isinstance(history, list):
            continue

        recent_prices = []
        for entry in history[-BASELINE_SAMPLES:]:
            try:
                value = float(entry.get("price"))
            except (AttributeError, TypeError, ValueError):
                continue

            if math.isfinite(value) and value > 0:
                recent_prices.append(value)

        if not recent_prices:
            continue

        reference_price = median(recent_prices)
        current_price = float(market[symbol]["price"])
        ratio = current_price / reference_price

        if ratio > MAX_PRICE_RATIO or ratio < 1 / MAX_PRICE_RATIO:
            raise RuntimeError(
                f"{symbol}: odrzucono podejrzany odczyt ceny "
                f"${current_price:.12g}; mediana ostatnich próbek "
                f"${reference_price:.12g} (stosunek {ratio:.2f}x). "
                "Historia i alerty nie zostały zaktualizowane."
            )


def main():
    try:
        print("🚀 Crypto Alerts start...")

        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            raise RuntimeError(
                "Brak TELEGRAM_BOT_TOKEN lub TELEGRAM_CHAT_ID w GitHub Secrets."
            )

        market = get_market()
        validate_market(market)
        validate_price_changes(market, load_storage())

        messages = []
        alerts, pending_storage = check_alerts(market, persist=False)
        if alerts:
            messages.append(alerts)

        news = get_news(pending_storage)
        if news:
            if isinstance(news, list):
                messages.extend(news)
            else:
                messages.append(news)

        if messages:
            sent = send_message("\n\n".join(messages))
            if not sent:
                raise RuntimeError("Nie udało się wysłać alertu na Telegram.")
        else:
            print("ℹ️ Brak nowych alertów.")

        # Zapisujemy historię i progi dopiero po potwierdzonej wysyłce
        # albo po przebiegu bez alertów. Błąd Telegrama nie zużywa progu.
        save_storage(pending_storage)

        print("✅ Crypto Alerts zakończył działanie.")

    except Exception as e:
        print(f"❌ Błąd: {type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    main()
