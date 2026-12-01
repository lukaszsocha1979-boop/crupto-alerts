
"""
Crypto Alerts
Alerts v1.8

Interwały:
15m / 30m / 1h / 4h / 1d

Progi:
9% / 18% / 24% / 30%
Następnie co 6%.

Ponowne alerty:
Próg zostaje ponownie uzbrojony po zejściu
zmiany ceny poniżej jego wartości.
"""

import time

from config import (
    NEXT_PRICE_ALERT_STEP,
    PRICE_ALERT_LEVELS,
    VOLUME_ALERT_PERCENT,
    GREEN,
    RED,
    BLUE
)

from storage import load_storage, save_storage


# Historia obejmuje 24 godziny i 10 minut.
HISTORY_SECONDS = 24 * 60 * 60 + 10 * 60

# Dopuszczalne odchylenie przy wyszukiwaniu ceny historycznej.
TIME_TOLERANCE_SECONDS = 7 * 60

# Ten sam próg dla tokena/interwału/kierunku może wrócić po godzinie.
SAME_LEVEL_COOLDOWN_SECONDS = 60 * 60

# Ogranicz serię alertów: jeden zbiorczy alert cenowy na token co 15 minut.
TOKEN_PRICE_ALERT_COOLDOWN_SECONDS = 15 * 60

# Próg uzbraja się ponownie dopiero po cofnięciu o 2 punkty procentowe.
ALERT_REARM_HYSTERESIS_PERCENT = 2


INTERVALS = {
    "15m": 15 * 60,
    "30m": 30 * 60,
    "1h": 60 * 60,
    "4h": 4 * 60 * 60,
    "1d": 24 * 60 * 60,
}


def _percent_change(old_price, new_price):
    if old_price in (None, 0):
        return 0.0

    return ((new_price - old_price) / old_price) * 100


def _valid_level(level):
    """Sprawdza, czy zapisany próg należy do aktualnej skali."""

    if level is None:
        return False

    try:
        level = float(level)
    except (TypeError, ValueError):
        return False

    if level in PRICE_ALERT_LEVELS:
        return True

    # Akceptuj też stare poziomy zapisane przed zmianą kroku z 6 na 12,
    # aby wdrożenie nowej skali nie wywołało ponownie tych samych alertów.
    return (
        level >= 30
        and (
            (level - 30) % NEXT_PRICE_ALERT_STEP == 0
            or (level - 30) % 6 == 0
        )
    )


def _highest_reached_level(change):
    """Zwraca najwyższy osiągnięty próg."""

    change = abs(change)
    levels = list(PRICE_ALERT_LEVELS)

    if change >= 30:
        next_level = 30 + NEXT_PRICE_ALERT_STEP

        while next_level <= change:
            levels.append(next_level)
            next_level += NEXT_PRICE_ALERT_STEP

    reached = [
        level for level in levels
        if change >= level
    ]

    return max(reached) if reached else None


def _update_alert_level(
    previous_level,
    current_change,
    last_alert_at,
    current_time
):
    """
    Aktualizuje próg i decyduje o wysłaniu alertu.

    Wyższy próg wysyłany jest od razu. Ten sam próg można ponowić
    najwcześniej po godzinie i dopiero po cofnięciu zmiany o 2 p.p.
    """
    magnitude = abs(current_change)
    highest = _highest_reached_level(magnitude)

    if previous_level is None or not _valid_level(previous_level):
        new_level = highest
        candidate = highest
    else:
        previous_level = float(previous_level)

        if highest is not None and highest > previous_level:
            new_level = highest
            candidate = highest
        elif highest == previous_level:
            return previous_level, None
        elif magnitude <= previous_level - ALERT_REARM_HYSTERESIS_PERCENT:
            # Wyraźne cofnięcie: wyższy próg jest ponownie uzbrojony.
            new_level = highest
            candidate = None
        else:
            # Małe wahanie wokół progu nie uzbraja go ponownie.
            return previous_level, None

    if candidate is None:
        return new_level, None

    if (
        last_alert_at is not None
        and current_time - float(last_alert_at) < SAME_LEVEL_COOLDOWN_SECONDS
    ):
        # Nie zużywaj ponownego uzbrojenia: po upływie cooldownu
        # warunek alertu ma zostać sprawdzony ponownie.
        return previous_level, None

    return new_level, candidate


def _find_price(history, target_time):
    """
    Wybiera najnowszą cenę zapisaną przed czasem docelowym.
    Nie korzysta z próbek z przyszłości.
    """

    candidates = []

    for entry in history:
        timestamp = entry.get("timestamp")
        price = entry.get("price")

        if timestamp is None or price is None:
            continue

        try:
            timestamp = float(timestamp)
            price = float(price)
        except (TypeError, ValueError):
            continue

        difference = target_time - timestamp

        if 0 <= difference <= TIME_TOLERANCE_SECONDS:
            candidates.append((timestamp, price))

    if not candidates:
        return None

    candidates.sort(
        key=lambda item: item[0],
        reverse=True
    )

    return candidates[0][1]


def _clean_history(history, current_time):
    """Usuwa wpisy starsze niż 24 godziny i 10 minut."""

    minimum_time = current_time - HISTORY_SECONDS
    cleaned = []

    for entry in history:

        try:
            timestamp = float(entry.get("timestamp"))
            price = float(entry.get("price"))

        except (TypeError, ValueError, AttributeError):
            continue

        if timestamp >= minimum_time and price > 0:
            cleaned.append({
                "timestamp": timestamp,
                "price": price
            })

    return cleaned


def check_alerts(market, persist=True):

    storage = load_storage()
    messages = []
    current_time = int(time.time())

    for symbol, data in market.items():

        price = data.get("price")
        volume = data.get("volume_24h")

        if price is None:
            continue

        try:
            price = float(price)

            if price <= 0:
                raise ValueError("Cena musi być większa od zera")

        except (TypeError, ValueError):
            print(f"❌ {symbol}: nieprawidłowa cena")
            continue

        token = storage.get(symbol, {})

        history = token.get("price_history", [])

        if not isinstance(history, list):
            history = []

        history.append({
            "timestamp": current_time,
            "price": price
        })

        history = _clean_history(history, current_time)

        token["price_history"] = history

        alert_levels = token.get("alert_levels", {})

        if not isinstance(alert_levels, dict):
            alert_levels = {}

        token_price_messages = []

        for interval_name, interval_seconds in INTERVALS.items():

            target_time = current_time - interval_seconds

            old_price = _find_price(history, target_time)

            if old_price is None:
                continue

            change = _percent_change(old_price, price)

            interval_state = alert_levels.get(
                interval_name,
                {"up": None, "down": None}
            )

            if not isinstance(interval_state, dict):
                interval_state = {
                    "up": None,
                    "down": None
                }

            # Ruch wzrostowy.
            if change > 0:

                interval_state["down"] = None

                alert_history = interval_state.setdefault("last_alert_at", {})
                if not isinstance(alert_history, dict):
                    alert_history = {}
                    interval_state["last_alert_at"] = alert_history

                level_key = f"up_{_highest_reached_level(change)}"
                new_level, alert_level = _update_alert_level(
                    interval_state.get("up"),
                    change,
                    alert_history.get(level_key),
                    current_time
                )

                interval_state["up"] = new_level

                if alert_level is not None:
                    alert_history[f"up_{alert_level}"] = current_time

                if alert_level is not None:

                    token_price_messages.append(
                        f"{GREEN} {symbol} "
                        f"+{change:.2f}% / {interval_name} "
                        f"(próg {alert_level}%)"
                    )

            # Ruch spadkowy.
            elif change < 0:

                interval_state["up"] = None

                alert_history = interval_state.setdefault("last_alert_at", {})
                if not isinstance(alert_history, dict):
                    alert_history = {}
                    interval_state["last_alert_at"] = alert_history

                level_key = f"down_{_highest_reached_level(change)}"
                new_level, alert_level = _update_alert_level(
                    interval_state.get("down"),
                    change,
                    alert_history.get(level_key),
                    current_time
                )

                interval_state["down"] = new_level

                if alert_level is not None:
                    alert_history[f"down_{alert_level}"] = current_time

                if alert_level is not None:

                    token_price_messages.append(
                        f"{RED} {symbol} "
                        f"{change:.2f}% / {interval_name} "
                        f"(próg -{alert_level}%)"
                    )

            # Powrót dokładnie do poziomu odniesienia.
            else:

                interval_state["up"] = None
                interval_state["down"] = None

            alert_levels[interval_name] = interval_state

        token["alert_levels"] = alert_levels

        # Zbierz wszystkie interwały dla tokena w jeden alert i ogranicz
        # częstotliwość do jednego powiadomienia cenowego na 15 minut.
        last_token_price_alert = token.get("last_price_alert_at")
        try:
            last_token_price_alert = (
                float(last_token_price_alert)
                if last_token_price_alert is not None else None
            )
        except (TypeError, ValueError):
            last_token_price_alert = None

        pending_price_alerts = token.get("pending_price_alerts", {})
        if not isinstance(pending_price_alerts, dict):
            pending_price_alerts = {}

        # Zachowaj najnowszy sygnał dla każdego interwału, zamiast go gubić
        # podczas cooldownu. Po jego upływie wyślij zbiorcze podsumowanie.
        for price_message in token_price_messages:
            parts = price_message.split()
            interval_key = parts[-3] if len(parts) >= 3 else price_message
            direction_key = "up" if "+" in price_message else "down"
            pending_price_alerts[f"{interval_key}_{direction_key}"] = price_message

        cooldown_finished = (
            last_token_price_alert is None
            or current_time - last_token_price_alert >= TOKEN_PRICE_ALERT_COOLDOWN_SECONDS
        )
        if pending_price_alerts and cooldown_finished:
            messages.extend(pending_price_alerts.values())
            pending_price_alerts = {}
            token["last_price_alert_at"] = current_time

        token["pending_price_alerts"] = pending_price_alerts

        # Alerty wolumenowe.
        start_volume = token.get("start_volume")

        if volume is not None:

            try:
                volume = float(volume)

                if start_volume is None:

                    token["start_volume"] = volume

                elif start_volume and volume:

                    start_volume = float(start_volume)

                    volume_change = (
                        (volume - start_volume) / start_volume
                    ) * 100

                    if volume_change >= VOLUME_ALERT_PERCENT:

                        messages.append(
                            f"{BLUE} {symbol} "
                            f"Wolumen +{volume_change:.0f}%"
                        )

                        token["start_volume"] = volume

            except (TypeError, ValueError):
                print(
                    f"⚠️ {symbol}: nieprawidłowy wolumen"
                )

        storage[symbol] = token

    # W trybie transakcyjnym stan zwracamy do main.py i zapisujemy
    # dopiero po skutecznej wysyłce Telegrama (jeśli alert istnieje).
    if persist:
        save_storage(storage)

        if not messages:
            return None

        return "\n".join(messages)

    message = "\n".join(messages) if messages else None
    return message, storage
