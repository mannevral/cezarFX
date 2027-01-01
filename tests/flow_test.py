"""Executes main.py / editor.py / panel.py / preview.py against stand-ins for the
Java classes. Checks bookkeeping and navigation (apply, switch, remove, adjust
reopen, reset, failures, menu, preview, "back"), NOT the Android API calls."""
import os, sys, tempfile, types, copy
from unittest.mock import MagicMock

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
sys.path.insert(0, SRC)
tmp = tempfile.mkdtemp()
counter = [0]

def write(path, data):
    with open(path, "w") as f: f.write(data)

def read(path):
    with open(path) as f: return f.read()

class PhotoEntry:
    def __init__(self):
        self.imageId = 7; self.path = os.path.join(tmp, "orig.jpg"); write(self.path, "ORIG")
        self.orientation = 90; self.invert = 0; self.isVideo = False; self.isFiltered = False
        self.filterPath = self.imagePath = self.thumbPath = self.savedFilterState = None
        self.cropState = self.fullPaintPath = None
    def clone(self): return copy.copy(self)
    def isHighQuality(self): return True
    def isLivePhoto(self): return False
    def rebuildPhoto(self, hq):
        counter[0] += 1
        self.imagePath = os.path.join(tmp, f"img{counter[0]}.jpg")
        write(self.imagePath, "SEND(" + read(self.filterPath or self.path) + ")")

classes = {"org.telegram.messenger.MediaController$PhotoEntry": PhotoEntry}
loader = MagicMock()
loader.getDirectory.return_value.getAbsolutePath.return_value = tmp
classes["org.telegram.messenger.FileLoader"] = loader
utils = MagicMock(); utils.getImageOrientation.return_value = types.SimpleNamespace(first=0, second=0)
utils.dp.side_effect = lambda v: int(v)
classes["org.telegram.messenger.AndroidUtilities"] = utils



class Menu:
    """Enough of ItemOptions to walk the popup the way a finger would."""
    opened = []

    def __init__(self, root=None):
        self.root = root or self
        self.rows = []            # (kind, title, checked, runnable)
        self.shown = False
        self.dont = False
        if root is None:
            self.pages = [self]
            self.current = 0

    @classmethod
    def makeOptions(cls, container, resources, anchor, swipeback):
        menu = cls()
        cls.opened.append(menu)
        return menu

    def add(self, icon, text, run):
        self.rows.append(("add", text, False, run)); return self

    def addChecked(self, checked, text, run):
        self.rows.append(("check", text, checked, run)); return self

    def addGap(self):
        return self

    def _page(self):
        page = Menu(self.root)
        self.root.pages.append(page)
        page.foregroundIndex = len(self.root.pages) - 1
        return page

    def setGravity(self, gravity):
        self.gravity = gravity; return self
    def makeSwipeback(self): return self._page()
    def makeScrollableSwipeback(self, height): return self._page()
    def getLinearLayout(self):
        return types.SimpleNamespace(removeAllViews=self.rows.clear)
    def getSwipeBack(self): return self
    @property
    def lastLayout(self): return self
    def openSwipeback(self, page):
        self.dont = True; self.current = page.foregroundIndex
    def openForeground(self, index): self.current = index
    def closeForeground(self, animated=True): self.current = 0
    def dismiss(self):
        if self.dont:
            self.dont = False
        else:
            self.shown = False
    def show(self): self.shown = True

    def titles(self):
        return [r[1] for r in self.pages[self.current].rows]

    def checked(self):
        return [r[1] for r in self.pages[self.current].rows if r[2]]

    def press(self, title):
        page = self.pages[self.current]
        row = next(r for r in page.rows if r[1] == title or r[1].lstrip("✓ ") == title + "  ›")
        row[3]()
        page.dismiss()          # what every row does after its action


classes["org.telegram.ui.Components.ItemOptions"] = Menu


class SavedFilterState:
    def __init__(self):
        for n in ("enhanceValue", "softenSkinValue", "exposureValue", "contrastValue", "warmthValue",
                  "saturationValue", "fadeValue", "tintShadowsColor", "tintHighlightsColor",
                  "highlightsValue", "shadowsValue", "vignetteValue", "grainValue", "blurType",
                  "sharpenValue", "blurExcludeSize", "blurExcludeBlurSize", "blurAngle"):
            setattr(self, n, 0)
        self.blurExcludePoint = None
        self.curvesToolValue = types.SimpleNamespace(shouldBeSkipped=lambda: True)


class VideoView:
    def __init__(self):
        self.delegates = []; self.renders = 0
        self.eglThread = types.SimpleNamespace(requestRender=self._render,
                                               setFilterGLThreadDelegate=lambda d: None)
    def _render(self, *a): self.renders += 1
    def setDelegate(self, d): self.delegates.append(d)


classes["org.telegram.messenger.MediaController$SavedFilterState"] = SavedFilterState
classes["org.telegram.ui.Components.VideoEditTextureView"] = VideoView
java = types.ModuleType("java")
java.jclass = lambda name: classes.setdefault(name, MagicMock(name=name))
java.jarray = java.jint = java.jfloat = MagicMock()
java.cast = lambda cls, obj: obj


class _Proxy:
    def __init__(self, *a): pass


java.dynamic_proxy = lambda *a: _Proxy
sys.modules["java"] = java

au = types.ModuleType("android_utils")
au.R = au.OnClickListener = lambda fn: fn
au.run_on_ui_thread = lambda fn, delay=0: fn()
bp = types.ModuleType("base_plugin")
class BasePlugin:
    logs = []
    def log(self, m): self.logs.append(str(m))
    def hook_all_methods(self, *a, **k): return [1]
bp.BasePlugin = BasePlugin
hu = types.ModuleType("hook_utils")
hu.get_private_field = lambda o, n: getattr(o, n, None)
hu.set_private_field = lambda o, n, v: setattr(o, n, v)
sys.modules.update(android_utils=au, base_plugin=bp, hook_utils=hu)

import android_backend, editor, effects, filters, main, menu, video

class Bmp:
    def __init__(self, data): self.data = data; self.dead = False
    def recycle(self): self.dead = True
    def getWidth(self): return 640
    def getHeight(self): return 480
    def isRecycled(self): return self.dead

editor.load_upright = lambda p, a, i, m: Bmp(read(p))
editor.save_jpeg = lambda b, p, q: write(p, b.data)
editor.AndroidBackend = MagicMock()
effects.run = lambda eid, be, src: Bmp(f"{eid}({src.data})")

class Thread:
    def __init__(self, target, **k): self.target = target
    def start(self): self.target()
main.threading = types.SimpleNamespace(Thread=Thread, Event=__import__("threading").Event)
main.call_private = lambda obj, name, *a: getattr(obj, name)(*a) if name in ("isVisible", "isLivePhoto") else False

plugin = main.CezarImageFx()
plugin.on_plugin_load()
entry = PhotoEntry()
viewer = MagicMock()
viewer.imagesArrLocals.size.return_value = 1
viewer.imagesArrLocals.get.return_value = entry
viewer.currentIndex = 0; viewer.sendPhotoType = 0; viewer.currentEditMode = 0
viewer.isVisible.return_value = True
viewer.itemsLayout.findViewWithTag.return_value = MagicMock()

def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        print("\n".join(plugin.logs)); sys.exit(1)

plugin._start(viewer, "y2k:extreme")
check("apply: file to send holds the effect", read(entry.imagePath) == "SEND(y2k:extreme(ORIG))")
check("apply: original untouched", read(entry.path) == "ORIG")
first = entry.imagePath
plugin._start(viewer, "y2k:extreme")
check("same effect again is ignored", entry.imagePath == first)
plugin._start(viewer, "vibe:extreme")
check("switch: built from original, not stacked", read(entry.imagePath) == "SEND(vibe:extreme(ORIG))")
check("switch: old files deleted", not os.path.exists(first))
plugin._start(viewer, "vibe:soft")
check("other level: built from original, not stacked", read(entry.imagePath) == "SEND(vibe:soft(ORIG))")
plugin._start(viewer, "vibe:extreme")

# stock "adjust" used after the effect, then reopened
write(entry.filterPath, "tuned(vibe:extreme(ORIG))"); entry.savedFilterState = object()
param = types.SimpleNamespace(thisObject=viewer, args=[2])
plugin._before_edit_mode(param)
check("adjust reopen reads the effect output", read(entry.path) == "vibe:extreme(ORIG)" and entry.orientation == 0)
plugin._after_edit_mode(param)
check("adjust reopen: path restored", read(entry.path) == "ORIG" and entry.orientation == 90)

plugin._start(viewer, None)
check("remove: back to the original", entry.filterPath is None and entry.imagePath is None
      and entry.savedFilterState is None and not entry.isFiltered)

# an "adjust" result that existed before the effect comes back on removal
entry.filterPath = os.path.join(tmp, "adj.jpg"); write(entry.filterPath, "adj(ORIG)")
entry.isFiltered = True; state = entry.savedFilterState = object()
plugin._start(viewer, "y2k:extreme")
check("effect goes on top of earlier adjust", read(entry.imagePath) == "SEND(y2k:extreme(adj(ORIG)))")
plugin._start(viewer, None)
check("remove restores earlier adjust", read(entry.imagePath) == "SEND(adj(ORIG))"
      and entry.savedFilterState is state)

viewer.isVisible.return_value = False
before = entry.imagePath
plugin._start(viewer, "vibe:extreme")
check("editor closed mid-way: entry unchanged", entry.imagePath == before)
viewer.isVisible.return_value = True

effects.run = MagicMock(side_effect=RuntimeError("GL"))
plugin._start(viewer, "vibe:extreme")
check("processing error: entry unchanged, not stuck", entry.imagePath == before and not plugin.busy)

plugin.records[editor.key_of(entry)] = types.SimpleNamespace(hd_before=None)
plugin._before_reset(types.SimpleNamespace(thisObject=entry))
check("app reset forgets the effect", editor.key_of(entry) not in plugin.records)

viewer.itemsLayout.findViewWithTag.return_value = None
plugin._button_for(viewer)
added = viewer.itemsLayout.addView.call_args[0][0]
check("toolbar button is an ImageView (no text baseline)",
      added is java.jclass("android.widget.ImageView").return_value)

# ---- popup menu ----
effects.run = lambda eid, be, src: Bmp(f"{eid}({src.data})")
calls = []


def fake_private(obj, name, *a):
    if name in ("isVisible", "isLivePhoto"):
        return getattr(obj, name)(*a)
    if name == "hasAnimatedMediaEntities":
        return False
    calls.append(name)
    if name == "getCurrentVideoEditedInfo":
        return ("edited", video.effect_of(obj.editState.savedFilterState))
    return None


main.call_private = fake_private
viewer.itemsLayout.findViewWithTag.return_value = MagicMock()
entry = PhotoEntry()
viewer.imagesArrLocals.get.return_value = entry
plugin.records.clear()


def open_menu():
    plugin._open_menu(viewer)
    return Menu.opened[-1]


m = open_menu()
check("popup: ORIGINAL, 2000s, VIBE, four categories", [t.replace("  ›", "") for t in m.titles()] == [
    "ORIGINAL", "2000s", "2021 VIBE", "CAMERA SIGNATURES", "ANALOG FILM", "DIGITAL ERA", "CREATIVE FX",
    "UPSCALE", "AI UPSCALE"])
check("popup hangs off its right edge", m.gravity == java.jclass("android.view.Gravity").RIGHT)
check("popup uses a handful of pages, built once", len(m.pages) == 5)

seen = []
for item in filters.MAIN_MENU:
    category = isinstance(item, filters.FilterCategory)
    for prof in (item.profiles if category else [item]):
        for level in filters.INTENSITIES:
            m = open_menu()
            if category:
                m.press(item.title)
            m.press(prof.title)
            assert m.shown, "navigation closed the popup at " + prof.title
            m.press(level.title)
            assert not m.shown, "picking a level did not close the popup"
            want = f"SEND({prof.id}:{level.key}(ORIG))"
            assert read(entry.imagePath) == want, (read(entry.imagePath), want)
            seen.append(want)
check("all %d variants reachable and applied from the original" % len(seen),
      len(seen) == len(filters.PROFILES) * 3)
check("Zeiss is in the cameras", {p.id for p in filters.CAMERA} >= {
    "zeiss_t", "zeiss_planar", "zeiss_distagon", "zeiss_biotar"})

m = open_menu()
m.press("CAMERA SIGNATURES"); m.press("ZEISS PLANAR")
check("levels page lists three levels", m.titles() == ["ZEISS PLANAR", "I · SOFT", "II · CLASSIC", "III · EXTREME"])
m.press("ZEISS PLANAR")        # the back row
check("back from levels returns to the category", m.current != 0 and "ZEISS T*  ›" in m.titles() and m.shown)
m.press("CAMERA SIGNATURES")
check("back from category returns to the main menu", m.current == 0 and m.shown)
m.press("2000s"); m.press("2000s")
check("back from 2000s levels returns to the main menu", m.current == 0 and m.shown and not m.dont)
m.press("ORIGINAL")
check("ORIGINAL removes the effect", entry.filterPath is None and entry.imagePath is None and not m.shown)

# ---- upscale and the HD switch ----
class Small(PhotoEntry):
    highQuality = None
    def isHighQuality(self): return bool(self.highQuality)
    def rebuildPhoto(self, hq):
        self.built_hq = hq
        PhotoEntry.rebuildPhoto(self, hq)


clones = []
Small.clone = lambda self: clones.append(copy.copy(self)) or clones[-1]
small = Small()
small.imageId = 9
viewer.imagesArrLocals.get.return_value = small
plugin._start(viewer, "upscale:classic")
check("upscale: HD turned on, file built in HD", small.highQuality is True and clones[-1].built_hq is True
      and read(small.imagePath) == "SEND(upscale:classic(ORIG))")
viewer.compressItem.setPhotoState.assert_called_with(True)
plugin._start(viewer, "upscale:extreme")
plugin._start(viewer, "y2k:soft")
check("another effect: previous HD choice returns", small.highQuality is False and clones[-1].built_hq is False)
plugin._start(viewer, "upscale:soft")
plugin._start(viewer, None)
check("ORIGINAL after upscale: HD choice returns", small.highQuality is False and small.imagePath is None)
plugin._start(viewer, "upscale:soft")
plugin._before_reset(types.SimpleNamespace(thisObject=small))
check("app reset after upscale: HD choice returns", small.highQuality is False)

# ---- neural upscale: progress, HD, cancel ----
plain_run = effects.run
small = Small()
small.imageId = 11
viewer.imagesArrLocals.get.return_value = small
progress_seen = []


def fake_neural_run(effect_id, backend, source):
    callback = editor.AndroidBackend.call_args[0][0]
    progress_seen.append((callback(0, 4), callback(2, 4)))
    return plain_run(effect_id, backend, source)


effects.run = fake_neural_run
plugin._start(viewer, "neural:classic")
check("neural: applied, HD on, progress goes on", progress_seen == [(True, True)]
      and small.highQuality is True and read(small.imagePath) == "SEND(neural:classic(ORIG))")


class Cancelled(Exception):
    pass


def cancelled_run(effect_id, backend, source):
    plugin.cancel.set()
    assert editor.AndroidBackend.call_args[0][0](1, 4) is False
    raise Cancelled()


effects.run = cancelled_run
before = (small.filterPath, small.imagePath, small.highQuality)
viewer.containerView.addView.reset_mock()
errors = []
plugin._error = lambda v, text: errors.append(text)
plugin._start(viewer, "neural:extreme")
check("neural: cancel leaves the photo as it was, silently",
      (small.filterPath, small.imagePath, small.highQuality) == before and not errors
      and not plugin.busy)
del plugin._error
effects.run = plain_run
plugin._start(viewer, None)
check("neural: ORIGINAL returns the photo and HD choice", small.imagePath is None and small.highQuality is False)

# ---- settings ----
ui_module = types.ModuleType("ui"); settings = types.ModuleType("ui.settings")
settings.Header = lambda text: ("header", text)
settings.Text = lambda **kw: kw
cu = types.ModuleType("client_utils"); cu.get_last_fragment = lambda: None
sys.modules.update({"ui": ui_module, "ui.settings": settings, "client_utils": cu})
rows = plugin.create_settings()
rows[1]["on_click"](None)
browser = java.jclass("org.telegram.messenger.browser.Browser")
check("settings row opens the channel", browser.openUrl.call_args[0][1] == "https://t.me/cezarurod")

# ---- video ----
clip = PhotoEntry()
clip.imageId = 8; clip.isVideo = True
viewer.imagesArrLocals.get.return_value = clip
viewer.editState = types.SimpleNamespace(savedFilterState=None)
viewer.videoTextureView = VideoView()
viewer.bitrate = 2000000
viewer.videoConvertSupported = True
viewer.placeProvider.isPhotoChecked.return_value = False


def pick(*path):
    m = open_menu()
    for title in path:
        m.press(title)


check("video: no upscale offered",
      not {"UPSCALE  ›", "AI UPSCALE  ›"} & set(open_menu().titles()))
pick("ANALOG FILM", "KODAK GOLD 200", "III · EXTREME")
state = clip.savedFilterState
check("video: effect stored in the edit state", video.effect_of(state) == "gold200:extreme"
      and viewer.editState.savedFilterState is state and clip.isFiltered)
check("video: info for sending refreshed", clip.editedInfo == ("edited", "gold200:extreme"))
check("video: item selected, size estimate updated", "setPhotoChecked" in calls and "updateVideoInfo" in calls)
check("video: editor redraws with the effect", viewer.videoTextureView.delegates[-1] is not None
      and viewer.videoTextureView.renders == 1)
check("video: no files rendered, original untouched", clip.filterPath is None and clip.imagePath is None)
check("video: new state starts with the app's blur defaults", state.blurExcludeSize == 0.35 and state.blurType == 0)
m = open_menu()
check("video: applied filter marked", "✓ ANALOG FILM  ›" in m.titles())
pick("2000s", "I · SOFT")
check("video: switching replaces the effect", video.effect_of(clip.savedFilterState) == "y2k:soft")
pick("ORIGINAL")
check("video: ORIGINAL leaves no edit behind", clip.savedFilterState is None and not clip.isFiltered
      and clip.editedInfo == ("edited", None) and viewer.videoTextureView.delegates[-1] is None)

mine = SavedFilterState(); mine.contrastValue = 30
clip.savedFilterState = viewer.editState.savedFilterState = mine
pick("2021 VIBE", "II · CLASSIC")
check("video: user's adjustments kept under the effect", clip.savedFilterState.contrastValue == 30
      and video.effect_of(mine) is None)
pick("ORIGINAL")
check("video: removal keeps the user's adjustments", clip.savedFilterState.contrastValue == 30
      and video.effect_of(clip.savedFilterState) is None)

viewer.bitrate = -2
pick("2000s", "II · CLASSIC")
check("video that cannot be re-encoded is refused", video.effect_of(clip.savedFilterState) is None)
viewer.bitrate = 2000000
check("codes are unique and survive float storage", len(video.EFFECT_BY_CODE) == (len(filters.PROFILES) - len(filters.PHOTO_ONLY)) * 3
      and all(__import__("struct").unpack("f", __import__("struct").pack("f", c))[0] == c for c in video.EFFECT_BY_CODE))
plugin.on_plugin_unload()
check("unload stops frame processing", not plugin.frames.active)
print("all checks passed")
