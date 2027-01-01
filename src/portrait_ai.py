"""On-device subject segmentation backed by ExteraGram's bundled ML Kit dependency.

The model is downloaded by Google Play services on first use and runs locally.
"""
import threading
import time

from java import dynamic_proxy, jclass

InputImage = jclass("com.google.mlkit.vision.common.InputImage")
SubjectSegmentation = jclass("com.google.mlkit.vision.segmentation.subject.SubjectSegmentation")
SubjectSegmenterOptions = jclass("com.google.mlkit.vision.segmentation.subject.SubjectSegmenterOptions")
OnSuccessListener = jclass("com.google.android.gms.tasks.OnSuccessListener")
OnFailureListener = jclass("com.google.android.gms.tasks.OnFailureListener")
CountDownLatch = jclass("java.util.concurrent.CountDownLatch")
TimeUnit = jclass("java.util.concurrent.TimeUnit")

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


def _client():
    global _segmenter
    if _segmenter is None:
        jclass("org.telegram.messenger.ApplicationLoader").ensureMlKitInitialized()
        options = SubjectSegmenterOptions.Builder().enableForegroundBitmap().build()
        _segmenter = SubjectSegmentation.getClient(options)
    return _segmenter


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
            bitmap = result[0].getForegroundBitmap() if result[0] is not None else None
            if bitmap is None:
                raise RuntimeError("AI Portrait: ML Kit не вернул маску объекта")
            return bitmap
        raise RuntimeError("AI Portrait: модель ML Kit не загрузилась: " + str(last_error))
