# Layout of the installer window, read by dmgbuild. Run it through build.sh --dmg.
import os

app = defines["app"]  # noqa: F821  (dmgbuild provides this)
here = defines["here"]  # noqa: F821

format = "UDZO"
files = [app]  # library licenses are inside it, at Contents/Resources/Licenses.txt
symlinks = {"Applications": "/Applications"}
icon = os.path.join(here, "..", "icon.icns")
background = os.path.join(here, "background.png")  # the @2x version is picked up too
window_rect = ((200, 160), (640, 420))
default_view = "icon-view"
icon_size = 128
text_size = 13
icon_locations = {os.path.basename(app): (170, 210), "Applications": (470, 210)}
