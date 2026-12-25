from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from terminal_theme import KittyTheme,palette,tokens

class ThemeTests(TestCase):
    def test_include_order_and_same_roles_as_dual_audio(self):
        with TemporaryDirectory() as d:
            base=Path(d);root=base/"kitty.conf"; child=base/"theme.conf"
            root.write_text("background_opacity 0.80\nbackground #111111\ninclude theme.conf\nforeground #eeeeee\n")
            child.write_text("background #202018\nforeground #e5e3d6\nactive_border_color #C3CD7C\ncolor3 #A2D0C2\ncolor1 #FFB4AB\nsecret #112233\n")
            p=palette(root);t=tokens(p)
            self.assertEqual(t["--bg"],"#202018")
            self.assertEqual(t["--text"],"#eeeeee")
            self.assertEqual(t["--accent"],"#c3cd7c")
            self.assertEqual(t["--ok"],"#a2d0c2")
            self.assertNotIn("secret",p)

    def test_refresh_and_keep_last_on_incomplete_theme(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"kitty.conf";child=Path(d)/"theme.conf"
            root.write_text("include theme.conf\n")
            child.write_text("background #151515\nforeground #ededed\ncolor2 #aabbcc\n")
            clock=[0.]
            s=KittyTheme(root,lambda:clock[0])
            one=s.snapshot()
            child.write_text("background #303030\nforeground #ffffff\ncursor #fedcba\n")
            clock[0]=1.
            self.assertEqual(s.snapshot(),one)
            clock[0]=2.1
            two=s.snapshot()
            self.assertEqual(two["colors"]["--bg"],"#303030")
            self.assertEqual(two["colors"]["--accent"],"#fedcba")
            self.assertEqual(two["revision"],one["revision"]+1)
            child.write_text("background invalid\n")
            clock[0]=4.2
            self.assertEqual(s.snapshot(),two)

    def test_cycle_and_invalid_values_fall_back_without_reading_other_keys(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"kitty.conf";child=Path(d)/"two.conf"
            root.write_text("include two.conf\nbackground #202020\n")
            child.write_text("include kitty.conf\nforeground #ffffff\ncolor3 #nothex\n")
            t=KittyTheme(root).snapshot()
            self.assertEqual(t["source"],"kitty")
            self.assertEqual(t["colors"]["--bg"],"#202020")
            self.assertEqual(KittyTheme(Path(d)/"absent").snapshot()["source"],"default")
