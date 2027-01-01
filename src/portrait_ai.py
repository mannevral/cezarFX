"""On-device subject segmentation backed by ExteraGram's bundled ML Kit dependency.

The model is downloaded by Google Play services on first use and runs locally.
"""
import threading
import time

from java import dynamic_proxy, jarray, jclass, jint

InputImage = jclass("com.google.mlkit.vision.common.InputImage")
SubjectSegmentation = jclass("com.google.mlkit.vision.segmentation.subject.SubjectSegmentation")
SubjectSegmenterOptions = jclass("com.google.mlkit.vision.segmentation.subject.SubjectSegmenterOptions")
OnSuccessListener = jclass("com.google.android.gms.tasks.OnSuccessListener")
OnFailureListener = jclass("com.google.android.gms.tasks.OnFailureListener")
CountDownLatch = jclass("java.util.concurrent.CountDownLatch")
TimeUnit = jclass("java.util.concurrent.TimeUnit")
Bitmap = jclass("android.graphics.Bitmap")
BitmapConfig = jclass("android.graphics.Bitmap$Config")

_lock = threading.Lock()
_segmenter = None


class _Success(dynamic_proxy(OnSuccessListener)):
    def __init__(self, result, latch):
        super().__init__()
        self.result = result
        self.latch = latch

    def onSuccess(self, value):
        self.result[0] = value
        self.latch.countDown()


class _Failure(dynamic_proxy(OnFailureListener)):
    def __init__(self, error, latch):
        super().__init__()
        self.error = error
        self.latch = latch

    def onFailure(self, value):
        self.error[0] = value
        self.latch.countDown()


def _invoke_noarg(target, name):
    """Call a Java no-argument method through reflection, not bridge attributes."""
    method = target.getClass().getMethod(name)
    return method.invoke(target)


def _build_options():
    """Support ML Kit builds with bitmap, mask, or both output APIs."""
    builder = SubjectSegmenterOptions.Builder()
    enabled = []
    failures = []
    for name in ("enableForegroundBitmap", "enableForegroundConfidenceMask"):
        try:
            _invoke_noarg(builder, name)
            enabled.append(name)
        except Exception as error:
            failures.append(name + ": " + str(error))
    if not enabled:
        raise RuntimeError(
            "ML Kit SubjectSegmenterOptions не поддерживает вывод foreground bitmap/mask. "
            + "; ".join(failures)
        )
    return _invoke_noarg(builder, "build")


def _client():
    global _segmenter
    if _segmenter is None:
        options = _build_options()
        _segmenter = SubjectSegmentation.getClient(options)
    return _segmenter


def _result_bitmap(value, width, height):
    """Use Java reflection to avoid Python bridge ambiguity with getters."""
    result_class = value.getClass()
    try:
        method = result_class.getMethod("getForegroundBitmap")
        bitmap = method.invoke(value)
        if bitmap is not None:
            return bitmap
    except Exception:
        pass

    # Fallback: create an alpha bitmap from ML Kit's confidence mask.
    try:
        method = result_class.getMethod("getForegroundConfidenceMask")
        confidence = method.invoke(value)
    except Exception as error:
        raise RuntimeError("ML Kit не предоставляет foreground bitmap или confidence mask: " + str(error))
    if confidence is None:
        raise RuntimeError("ML Kit не вернул foreground bitmap или confidence mask")
    pixels = jarray(jint)(width * height)
    for index in range(width * height):
        alpha = max(0, min(255, int(float(confidence.get(index)) * 255.0)))
        color = (alpha << 24) | 0x00FFFFFF
        if color >= 0x80000000:
            color -= 0x100000000
        pixels[index] = color
    bitmap = Bitmap.createBitmap(width, height, BitmapConfig.ARGB_8888)
    bitmap.setPixels(pixels, 0, width, 0, 0, width, height)
    return bitmap


def segment(source, timeout_seconds=90):
    """Return ML Kit's foreground-masked bitmap, or raise a useful error."""
    if source is None or source.isRecycled():
        raise ValueError("нет изображения для AI Portrait")
    with _lock:
        client = _client()
        input_image = InputImage.fromBitmap(source, 0)
        last_error = None
        for attempt in range(16):
            latch = CountDownLatch(1)
            result = [None]
            error = [None]
            task = client.process(input_image)
            task.addOnSuccessListener(_Success(result, latch))
            task.addOnFailureListener(_Failure(error, latch))
            if not getattr(latch, "await")(int(timeout_seconds), TimeUnit.SECONDS):
                raise RuntimeError("AI Portrait: сегментация не успела завершиться")
            if error[0] is not None:
                last_error = str(error[0])
                lowered = last_error.lower()
                if ("optional module" in lowered or "download" in lowered) and attempt < 15:
                    time.sleep(2.0)
                    continue
                raise RuntimeError("AI Portrait: " + last_error)
            if result[0] is None:
                raise RuntimeError("AI Portrait: ML Kit вернул пустой результат")
            bitmap = _result_bitmap(result[0], int(source.getWidth()), int(source.getHeight()))
            if bitmap is None:
                raise RuntimeError("AI Portrait: ML Kit не вернул маску объекта")
            return bitmap
        raise RuntimeError("AI Portrait: модель ML Kit не загрузилась: " + str(last_error))
