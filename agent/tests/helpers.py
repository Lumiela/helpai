# -*- coding: utf-8 -*-
import tempfile
from pathlib import Path

from plugagent.config import PlugSpec, Settings
from plugagent.controller import Plug
from plugagent.log import JsonlLog
from plugagent.shelly import ShellyClient

from .fake_shelly import FakeShelly

MAC = "A0B1C2D3E4F5"


def make_settings(tmp: Path, **kw) -> Settings:
    s = Settings(iid="i-test0001", mqtt_user="i-test0001", mqtt_password="brokerpw", ui_key="k3y",
                 data_dir=tmp / "data", collector_log_dir=tmp / "collector")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def make_plug(tmp: Path, fake: FakeShelly = None, settings: Settings = None, cube="CUBE001"):
    fake = fake or FakeShelly(mac=MAC)
    settings = settings or make_settings(tmp)
    log = JsonlLog(settings.log_dir)
    client = ShellyClient("192.168.0.50", transport=fake.transport())
    plug = Plug(PlugSpec(mac=MAC, cube=cube, host="192.168.0.50"), settings, log, client)
    return plug, fake, log, settings


class TmpDirMixin:
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()
