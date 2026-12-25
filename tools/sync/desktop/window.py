"""RGB Light GTK window. All Bluetooth and capture work stays in the host service."""
import sys
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, GLib, Gtk, WebKit

APP_ID = "local.rgb.LightRelease0224"
HOME = "http://127.0.0.1:8815/"
GLib.set_prgname(APP_ID)
GLib.set_application_name("RGB Light")


def navigation(view, decision, kind):
    if kind == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION:
        decision.ignore()
        return True
    if kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
        uri = decision.get_navigation_action().get_request().get_uri()
        if not uri.startswith(HOME):
            decision.ignore()
            return True
    return False


def activate(app):
    existing = app.get_active_window()
    if existing:
        existing.present()
        return
    window = Gtk.ApplicationWindow(application=app, title="[ RGB LIGHT ]  /  0.2.24")
    window.set_default_size(520, 680)
    window.set_icon_name(APP_ID)
    window.set_titlebar(Gtk.HeaderBar())
    web = WebKit.WebView()
    # App-local alpha only; compositor may choose an opaque surface.
    rgba = Gdk.RGBA()
    rgba.parse("rgba(0,0,0,0)")
    web.set_background_color(rgba)
    window.add_css_class("rgb-terminal-window")
    css = Gtk.CssProvider()
    css.load_from_data(b".rgb-terminal-window { background: transparent; } .rgb-terminal-window headerbar { background: rgba(24,24,30,0.9); }")
    Gtk.StyleContext.add_provider_for_display(window.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    web.connect("decide-policy", navigation)
    web.connect("close", lambda *_: window.close())
    web.load_uri(HOME)
    window.set_child(web)
    window.present()


if __name__ == "__main__":
    application = Gtk.Application(application_id=APP_ID)
    application.connect("activate", activate)
    sys.exit(application.run(sys.argv))
