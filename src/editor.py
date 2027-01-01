"""Writes an effect into the stock edit state of a photo (filterPath / imagePath / thumbPath).

These are the fields Telegram's own "adjust" tool fills, so cropping, drawing,
HD rebuild and sending keep working. The original file is only ever read.
"""

import os
import time

from java import jclass

import effects
import filters
from android_backend import AndroidBackend, load_upright, save_jpeg

AndroidUtilities = jclass("org.telegram.messenger.AndroidUtilities")
FileLoader = jclass("org.telegram.messenger.FileLoader")

MAX_SIDE = 2560
THUMB_SIDE = 512
KEEP_SECONDS = 3 * 24 * 3600


def work_dir():
    path = os.path.join(str(FileLoader.getDirectory(FileLoader.MEDIA_DIR_CACHE).getAbsolutePath()), "cezarfx")
    os.makedirs(path, exist_ok=True)
    return path


def new_path(tag):
    return os.path.join(work_dir(), "%s_%d.jpg" % (tag, time.time_ns()))


def delete(path):
    if path:
        try:
            os.remove(str(path))
        except OSError:
            pass


def cleanup():
    folder = work_dir()
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if time.time() - os.path.getmtime(path) > KEEP_SECONDS:
                os.remove(path)
        except OSError:
            pass


def key_of(entry):
    return int(entry.imageId), str(entry.path)


class Record:
    """What the photo looked like before the first effect, to switch or remove it."""

    def __init__(self, entry):
        self.base = None            # copy of an "adjust" result that existed before
        self.saved_state = entry.savedFilterState
        self.was_filtered = bool(entry.isFiltered)
        self.effect = None
        self.chain = ()
        self.master = None          # private copy of the effect output
        self.hd_before = None       # HD choice replaced by the upscale, to give it back
        if entry.filterPath is not None:
            self.base = new_path("base")
            with open(str(entry.filterPath), "rb") as src, open(self.base, "wb") as dst:
                dst.write(src.read())


class Result:
    def __init__(self):
        self.filter_path = None
        self.image_path = None
        self.thumb_path = None
        self.master = None
        self.preview = None         # upright bitmap for the editor screen
        self.sizes = None           # upscalers only: (width, height, new width, new height)
        self.seconds = None         # neural upscale only: how long it took


def _load(path, max_side=MAX_SIDE):
    orientation = AndroidUtilities.getImageOrientation(path)
    return load_upright(path, int(orientation.first), int(orientation.second), max_side)


def _build_outputs(clone, result, high_quality):
    """imagePath through the app's own method (crop + drawing), then the thumbnail."""
    clone.imagePath = None
    clone.rebuildPhoto(high_quality)
    if clone.imagePath is None or not os.path.isfile(str(clone.imagePath)):
        raise RuntimeError("редактор не создал файл для отправки")
    result.image_path = str(clone.imagePath)
    thumb = _load(result.image_path, THUMB_SIDE)
    result.thumb_path = new_path("thumb")
    save_jpeg(thumb, result.thumb_path, 85)
    thumb.recycle()


def render(clone, record, effect_id, high_quality, progress=None, portrait_mask=None):
    """Worker thread. Accepts one effect ID or an ordered [(effect_id, repeat)] chain."""
    chain = ((effect_id, 1),) if isinstance(effect_id, str) else tuple(effect_id)
    if not chain:
        raise ValueError("effect chain is empty")
    result = Result()
    backend = AndroidBackend(progress)
    source = output = None
    try:
        source = _load(record.base or str(clone.path))
        started = time.time()
        output = effects.run_chain(chain, backend, source, portrait_mask=portrait_mask)
        names = [item[0].split(":")[0] for item in chain]
        if "neural" in names:
            result.seconds = time.time() - started
        if any(name in filters.PHOTO_ONLY for name in names):
            result.sizes = (source.getWidth(), source.getHeight(),
                            output.getWidth(), output.getHeight())
        source.recycle()
        result.master = new_path("master")
        save_jpeg(output, result.master, 95)
        result.filter_path = new_path("filter")
        save_jpeg(output, result.filter_path, 95)
        result.preview, output = output, None
        clone.filterPath = result.filter_path
        _build_outputs(clone, result, high_quality)
        return result
    except BaseException:
        for path in (result.master, result.filter_path, result.image_path, result.thumb_path):
            delete(path)
        raise
    finally:
        backend.close()
        for bitmap in (source, output):
            if bitmap is not None and not bitmap.isRecycled():
                bitmap.recycle()


def render_portrait_preview(entry, record, strength, mode="lite", mask=None):
    """Render a temporary portrait preview and return (output, reusable ML mask)."""
    source_path = (record.base if record is not None and record.base else
                   (entry.filterPath if entry.filterPath is not None else str(entry.path)))
    source = _load(str(source_path), 1280)
    backend = AndroidBackend()
    output = None
    try:
        amount = max(0.0, min(1.0, float(strength)))
        if mode == "ai":
            output, mask = effects.portrait_ai(backend, source, amount, mask)
        else:
            output = effects.portrait(backend, source, amount)
        return output, mask
    except BaseException:
        if output is not None and not output.isRecycled():
            output.recycle()
        raise
    finally:
        if source is not None and not source.isRecycled():
            source.recycle()
        backend.close()


def render_removal(clone, record, high_quality):
    """Worker thread: outputs for the photo without any effect."""
    result = Result()
    if record.base is not None:
        result.filter_path = new_path("filter")
        with open(record.base, "rb") as src, open(result.filter_path, "wb") as dst:
            dst.write(src.read())
    clone.filterPath = result.filter_path
    crop_or_paint = clone.cropState is not None or clone.fullPaintPath is not None
    if result.filter_path is not None or crop_or_paint:
        _build_outputs(clone, result, high_quality)
    result.preview = _load(result.filter_path or str(clone.path))
    return result


def commit(entry, record, result, removing):
    """UI thread: swap the finished files into the live entry."""
    for old in (entry.filterPath, entry.imagePath, entry.thumbPath):
        if old is not None and str(old) != str(entry.path):
            delete(old)
    delete(record.master)
    entry.filterPath = result.filter_path
    entry.imagePath = result.image_path
    entry.thumbPath = result.thumb_path
    record.master = result.master
    if removing:
        entry.savedFilterState = record.saved_state
        entry.isFiltered = record.was_filtered
        delete(record.base)
    else:
        entry.savedFilterState = None
        entry.isFiltered = True
