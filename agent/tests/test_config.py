# -*- coding: utf-8 -*-
import unittest

import yaml

from plugagent.config import ConfigError, load_settings, norm_mac, parse_plugs


class ConfigTest(unittest.TestCase):
    def test_norm_mac(self):
        self.assertEqual(norm_mac("a0:b1:c2:d3:e4:f5"), "A0B1C2D3E4F5")
        with self.assertRaises(ConfigError):
            norm_mac("a0b1")

    def test_parse_plugs(self):
        ps = parse_plugs({"plugs": [{"mac": "a0-b1-c2-d3-e4-f5", "cube": "CUBE001", "host": "192.168.0.50"},
                                    {"mac": "112233445566", "cube": "CUBE002"}]})
        self.assertEqual([(p.mac, p.cube, p.host) for p in ps],
                         [("A0B1C2D3E4F5", "CUBE001", "192.168.0.50"), ("112233445566", "CUBE002", None)])

    def test_parse_plugs_rejects(self):
        bad = [
            {},
            {"plugs": [{"mac": "A0B1C2D3E4F5", "cube": "cube1"}]},
            {"plugs": [{"mac": "A0B1C2D3E4F5", "cube": "CUBE001"}, {"mac": "A0B1C2D3E4F5", "cube": "CUBE002"}]},
            {"plugs": [{"mac": "A0B1C2D3E4F5", "cube": "CUBE001"}, {"mac": "112233445566", "cube": "CUBE001"}]},
            {"plugs": [{"mac": "A0B1C2D3E4F5", "cube": "CUBE001", "host": "x; rm -rf /"}]},
        ]
        for doc in bad:
            with self.assertRaises(ConfigError, msg=doc):
                parse_plugs(doc)

    def test_example_file_parses(self):
        from pathlib import Path
        p = Path(__file__).resolve().parents[2] / "plugs.example.yaml"
        with open(p, encoding="utf-8") as f:
            self.assertEqual(parse_plugs(yaml.safe_load(f))[0].cube, "CUBE001")

    def test_settings(self):
        s = load_settings({"IID": "i-3f9a2c1d", "MQTT_PASSWORD": "x", "POWER_LIMIT_W": "300", "ALERTS": "0"})
        self.assertEqual(s.mqtt_user, "i-3f9a2c1d", "브로커 사용자명 = 인스턴스 ID")
        self.assertEqual(s.power_limit_w, 300)
        self.assertIsNone(s.current_limit_a)
        self.assertFalse(s.alerts)
        self.assertEqual(s.topic_prefix("CUBE001"), "device/helpai.cube/CUBE001/plug")
        with self.assertRaises(ConfigError):
            load_settings({"IID": "Bad ID"})


if __name__ == "__main__":
    unittest.main()
