"""Loads the built .elyx with exteraless's own elyx_runtime (host Python, Java stubbed)."""
import sys, os, types, tempfile, shutil
from unittest.mock import MagicMock
sdk, archive = sys.argv[1], sys.argv[2]
sys.path.append(sdk)
java = types.ModuleType("java")
java.jclass = lambda n: MagicMock(name=n)
java.jarray = java.jint = java.jfloat = java.cast = MagicMock()
class _P:  # dynamic_proxy base
    def __init__(self, *a): pass
java.dynamic_proxy = lambda *a: _P
sys.modules["java"] = java
from elyx_runtime import loader, metadata
meta = metadata.read_metadata(archive)
print({k: meta[k] for k in ("id", "name", "version", "author", "permissions")})
work = tempfile.mkdtemp()
target = shutil.copy(archive, work)
record = {}
loader.load_plugin_record(record, target)
plugin = record["instance"]
print("class loaded:", type(plugin).__name__)
import importlib
for name in ("filters", "effects", "shaders", "editor", "android_backend", "menu", "video", "neural"):
    importlib.import_module("ElyxPlugins.cezar_image_fx." + name)
print("all modules import: ok")
from extera_utils import capability_scan
fn = [n for n in dir(capability_scan) if n.startswith("scan")]
print("scanners:", fn)
