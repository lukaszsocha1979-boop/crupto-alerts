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

    def test_price_formatting_adapts_to_token_price_scale(self):
        self.assertEqual(alerts._format_price(110.0), "$110")
        self.assertEqual(alerts._format_price(0.01234567), "$0.012346")
        self.assertEqual(alerts._format_price(0.000123456789), "$0.00012346")

    def test_new_price_threshold_is_sent_immediately(self):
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
            message = alerts.check_alerts(
                {"ZEUS": {"price": 110.0}}, persist=False
            )[0]

        self.assertIn("ZEUS", message)
        self.assertIn("+10.00%", message)
        self.assertIn("próg 9%", message)
        self.assertIn("Cena: $110", message)

    def test_opposite_directions_have_separate_levels(self):
        level, signal = alerts._update_alert_level(None, 42, None, 1000)
        self.assertEqual(level, 42)
        self.assertEqual(signal, 42)
        level, signal = alerts._update_alert_level(None, -42, None, 1000)
        self.assertEqual(level, 42)
        self.assertEqual(signal, 42)


if __name__ == "__main__":
    unittest.main()
