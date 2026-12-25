"""The owner's observed startup choices, with no light or player activity."""
import unittest
from unittest.mock import Mock
import engine
from music_follow import AUTO

class Startup(unittest.TestCase):
    def test_startup_is_the_observed_working_configuration(self):
        link=Mock()
        sync=engine.Sync(link)
        state=sync.state()
        self.assertEqual(state["mode"],"idle")
        self.assertEqual(state["brightness"],3)
        cfg=state["settings"]
        self.assertEqual(cfg["pilot"],AUTO)
        for key in ("scheduler_v2","weak_percussion","room_effects","color_separation"):
            self.assertIs(cfg[key],True)
        self.assertEqual(cfg["catalog_effect"],"auto")
        self.assertIs(cfg["instrument_reaction"],False)
        self.assertEqual(cfg["blink"],"Мягкий ритм")
        self.assertEqual(cfg["hue"],"Тональность")
        self.assertEqual(cfg["red"],80)
        self.assertEqual(cfg["sensitivity"],50)
        self.assertEqual(cfg["offset"],0)
        link.api.assert_not_called()
        sync.command("settings",3,options={"weak_percussion":False,"room_effects":False,"catalog_effect":"off"})
        self.assertFalse(sync.state()["settings"]["weak_percussion"])
        self.assertTrue(engine.Sync(None).state()["settings"]["weak_percussion"])
        link.api.assert_not_called()
