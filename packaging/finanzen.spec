# Baut den Programmordner: uv run --group packaging pyinstaller packaging/finanzen.spec
import re
import sys

from finanzen import __version__
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

version = None
if sys.platform == "win32":
    from PyInstaller.utils.win32 import versioninfo as vi

    numbers = tuple(int(n) for n in (re.findall(r"\d+", __version__) + ["0"] * 4)[:4])
    texts = {"FileDescription": "Finanzen", "ProductName": "Finanzen", "FileVersion": __version__, "ProductVersion": __version__}
    version = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[vi.StringFileInfo([vi.StringTable("040704B0", [vi.StringStruct(k, v) for k, v in texts.items()])]),
              vi.VarFileInfo([vi.VarStruct("Translation", [0x0407, 1200])])])

a = Analysis(
    ["start.py"],
    datas=collect_data_files("finanzen") + collect_data_files("sepaxml") + collect_data_files("xmlschema"),
    hiddenimports=collect_submodules("finanzen") + collect_submodules("fints") + collect_submodules("mt940")
    + ["_cffi_backend"],  # lädt pynacl erst zur Laufzeit
    excludes=["tkinter", "sqlite3"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Finanzen", icon="finanzen.ico", console=False, version=version,
          upx=False)
COLLECT(exe, a.binaries, a.datas, name="Finanzen", upx=False)
