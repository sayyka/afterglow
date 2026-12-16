# Recipe for PyInstaller. Run it through build.sh.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

a = Analysis(
    ["run.py"],
    datas=[("afterglow/ui", "afterglow/ui"), ("build/Licenses.txt", ".")] + collect_data_files("vaderSentiment"),
    hiddenimports=collect_submodules("kasa") + collect_submodules("keyring.backends") + collect_submodules("zeroconf"),
    excludes=["tkinter", "pytest", "matplotlib", "PIL", "scipy"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Afterglow", console=False)
files = COLLECT(exe, a.binaries, a.datas, name="Afterglow")
app = BUNDLE(
    files,
    name="Afterglow.app",
    icon="icon.icns",
    bundle_identifier="app.afterglow.lamp",
    version="1.1.0",
    info_plist={
        "NSMicrophoneUsageDescription": "Afterglow listens to the music in the room to set your light's color.",
        "NSLocalNetworkUsageDescription": "Afterglow finds and controls your light over your Wi-Fi.",
        "NSBonjourServices": ["_hue._tcp", "_nanoleafapi._tcp", "_wled._tcp"],
        "LSApplicationCategoryType": "public.app-category.music",
        "NSAppSleepDisabled": True,
        "LSMinimumSystemVersion": "14.0",
        "NSHighResolutionCapable": True,
    },
)
