import unittest
from unittest.mock import patch

import alerts


class PriceAlertTests(unittest.TestCase):
    def test_new_threshold_scale_uses_12_point_steps(self):
        self.assertEqual(alerts._highest_reached_level(30), 30)
        self.assertEqual(alerts._highest_reached_level(41.99), 30)
        self.assertEqual(alerts._highest_reached_level(42), 42)
        self.assertEqual(alerts._highest_reached_level(53.99), 42)
        self.assertEqual(alerts._highest_reached_level(54), 54)
        self.assertEqual(alerts._highest_reached_level(66), 66)

    def test_legacy_six_point_levels_remain_valid_during_migration(self):
        self.assertTrue(alerts._valid_level(36))
        self.assertTrue(alerts._valid_level(48))
        self.assertTrue(alerts._valid_level(42))

    def test_per_token_cooldown_queues_new_price_signal(self):
        now = 2_000_000_000
        state = {
            "ZEUS": {
                "price_history": [
                    {"timestamp": now - 900, "price": 100.0}
                ]
            }
        }

        with patch.object(alerts.time, "time", return_value=now), \
             patch.object(alerts, "load_storage", return_value=state), \
             patch.object(alerts, "save_storage"):
            first_message = alerts.check_alerts(
                {"ZEUS": {"price": 142.0}}, persist=False
            )[0]

        self.assertIn("ZEUS", first_message)
        self.assertIn("15m", first_message)
        self.assertEqual(state["ZEUS"]["last_price_alert_at"], now)

        # Pięć minut później pojawia się wyższy próg. Nie wysyłamy
        # kolejnego powiadomienia, ale zachowujemy najnowszy sygnał.
        state["ZEUS"]["price_history"].append(
            {"timestamp": now + 300 - 900, "price": 100.0}
        )
        with patch.object(alerts.time, "time", return_value=now + 300), \
             patch.object(alerts, "load_storage", return_value=state), \
             patch.object(alerts, "save_storage"):
            second_message, updated = alerts.check_alerts(
                {"ZEUS": {"price": 155.0}}, persist=False
            )

        self.assertIsNone(second_message)
        pending = updated["ZEUS"]["pending_price_alerts"]
        self.assertTrue(any("15m" in message and "55.00%" in message
                            for message in pending.values()))

    def test_opposite_directions_have_separate_levels(self):
        level, signal = alerts._update_alert_level(None, 42, None, 1000)
        self.assertEqual(level, 42)
        self.assertEqual(signal, 42)
        level, signal = alerts._update_alert_level(None, -42, None, 1000)
        self.assertEqual(level, 42)
        self.assertEqual(signal, 42)


if __name__ == "__main__":
    unittest.main()
