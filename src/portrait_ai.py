"""On-device subject segmentation backed by ExteraGram's bundled ML Kit dependency.

The model is downloaded by Google Play services on first use and runs locally.
"""
import threading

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
        options = SubjectSegmenterOptions.Builder().enableForegroundBitmap().build()
        _segmenter = SubjectSegmentation.getClient(options)
    return _segmenter


def segment(source, timeout_seconds=90):
    """Return ML Kit's foreground-masked bitmap, or raise a useful error."""
    if source is None or source.isRecycled():
        raise ValueError("нет изображения для AI Portrait")
    with _lock:
        client = _client()
        latch = CountDownLatch(1)
        result = [None]
        error = [None]
        task = client.process(InputImage.fromBitmap(source, 0))
        task.addOnSuccessListener(_Success(result, latch))
        task.addOnFailureListener(_Failure(error, latch))
        if not getattr(latch, "await")(int(timeout_seconds), TimeUnit.SECONDS):
            raise RuntimeError("AI Portrait: сегментация не успела завершиться")
        if error[0] is not None:
            message = str(error[0])
            if "optional module" in message.lower() or "download" in message.lower():
                raise RuntimeError("AI Portrait: модель ML Kit загружается. Подождите и попробуйте ещё раз")
            raise RuntimeError("AI Portrait: " + message)
        bitmap = result[0].getForegroundBitmap() if result[0] is not None else None
        if bitmap is None:
            raise RuntimeError("AI Portrait: ML Kit не вернул маску объекта")
        return bitmap
