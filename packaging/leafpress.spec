# PyInstaller spec: one windowed app for Windows (leafpress.exe) and macOS (leafpress.app).
# Build from the repository root:  pyinstaller packaging/leafpress.spec
import re
import sys
from PyInstaller.utils.hooks import collect_submodules

root = SPECPATH + "/.."
with open(root + "/src/leafpress/__init__.py", encoding="utf-8") as fh:
    VERSION = re.search(r'__version__ = "([^"]+)"', fh.read()).group(1)
# pypdf picks its encryption provider at run time; keep all of it.
hidden = collect_submodules("pypdf") + collect_submodules("cryptography.hazmat.primitives")

a = Analysis(
    [root + "/packaging/launch.py"],
    pathex=[root + "/src"],
    datas=[(root + "/src/leafpress/ui", "leafpress/ui")],
    hiddenimports=hidden + ["leafpress.api", "leafpress.app"],
    excludes=["tkinter", "unittest", "pydoc"],
)
pyz = PYZ(a.pure)
icon = root + ("/packaging/leafpress.icns" if sys.platform == "darwin" else "/packaging/leafpress.ico")

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="leafpress", console=False, icon=icon)
    coll = COLLECT(exe, a.binaries, a.datas, name="leafpress")
    app = BUNDLE(
        coll,
        name="leafpress.app",
        icon=icon,
        bundle_identifier="io.github.realaoss.leafpress",
        info_plist={
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.productivity",
        },
    )
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="leafpress", console=False, icon=icon,
              upx=False, version=None)
