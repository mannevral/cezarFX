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


def _invoke(target, name, *args):
    """Invoke a public Java method without relying on PyJNIus method binding.

    Resolve overloads by name and parameter compatibility, then pass an
    explicit Object[] to Method.invoke. This also works when the bridge does
    not expose ML Kit's fluent Builder methods as Python attributes.
    """
    Object = jclass("java.lang.Object")
    wanted = [arg.getClass() for arg in args]
    candidates = []
    for method in target.getClass().getMethods():
        if str(method.getName()) != name:
            continue
        parameter_types = method.getParameterTypes()
        if len(parameter_types) != len(args):
            continue
        compatible = True
        for index, actual in enumerate(wanted):
            expected = parameter_types[index]
            if not bool(expected.isAssignableFrom(actual)):
                compatible = False
                break
        if compatible:
            candidates.append(method)
    if not candidates:
        signatures = []
        for method in target.getClass().getMethods():
            if str(method.getName()) == name:
                signatures.append(str(method.toString()))
        raise AttributeError(
            "%s.%s(%d args) not found; candidates: %s" %
            (str(target.getClass().getName()), name, len(args),
             "; ".join(signatures) if signatures else "none")
        )
    arguments = jarray(Object)(list(args))
    last_error = None
    for method in candidates:
        try:
            return method.invoke(target, arguments)
        except Exception as error:
            last_error = error
    raise RuntimeError("Java reflection call %s failed: %s" % (name, last_error))


def _invoke_noarg(target, name):
    return _invoke(target, name)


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

    # Some bundled ML Kit revisions expose only per-subject output. Request
    # subject bitmaps as a second, independent way to build the foreground.
    try:
        SubjectResultOptions = jclass(
            "com.google.mlkit.vision.segmentation.subject.SubjectSegmenterOptions$SubjectResultOptions"
        )
        subject_builder = SubjectResultOptions.Builder()
        _invoke_noarg(subject_builder, "enableSubjectBitmap")
        subject_options = _invoke_noarg(subject_builder, "build")
        _invoke(builder, "enableMultipleSubjects", subject_options)
        enabled.append("enableMultipleSubjects(enableSubjectBitmap)")
    except Exception as error:
        failures.append("enableMultipleSubjects: " + str(error))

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
    """Read the foreground output across ML Kit API variants."""
    result_class = value.getClass()
    failures = []

    # The current API exposes getForegroundBitmap(). Some bundled builds expose
    # only a confidence-mask getter, so try both documented spellings.
    for name in ("getForegroundBitmap",):
        try:
            bitmap = _invoke(value, name)
            if bitmap is not None:
                return bitmap
        except Exception as error:
            failures.append(name + ": " + str(error))

    confidence = None
    for name in ("getForegroundConfidenceMask", "getForegroundMask"):
        try:
            confidence = _invoke(value, name)
            if confidence is not None:
                break
        except Exception as error:
            failures.append(name + ": " + str(error))
    if confidence is None:
        # Last fallback: compose the individually masked subject bitmaps into
        # a full-size transparent foreground canvas.
        try:
            subjects = _invoke(value, "getSubjects")
            subject_count = int(subjects.size())
            if subject_count > 0:
                output = Bitmap.createBitmap(int(width), int(height), BitmapConfig.ARGB_8888)
                Canvas = jclass("android.graphics.Canvas")
                canvas = Canvas(output)
                for index in range(subject_count):
                    subject = subjects.get(index)
                    subject_bitmap = _invoke_noarg(subject, "getBitmap")
                    if subject_bitmap is None:
                        continue
                    start_x = int(_invoke_noarg(subject, "getStartX"))
                    start_y = int(_invoke_noarg(subject, "getStartY"))
                    canvas.drawBitmap(subject_bitmap, float(start_x), float(start_y), None)
                return output
        except Exception as error:
            failures.append("getSubjects/getBitmap: " + str(error))
        raise RuntimeError(
            "ML Kit не вернул маску переднего плана или bitmap объекта. "
            + "; ".join(failures)
        )

    # Some ML Kit variants return FloatBuffer directly; others wrap the mask
    # in an object exposing getBuffer(), getWidth() and getHeight().
    mask_width, mask_height = int(width), int(height)
    try:
        mask_class = confidence.getClass()
        if mask_class.getName().endswith("SegmentationMask"):
            mask_width = int(_invoke(confidence, "getWidth"))
            mask_height = int(_invoke(confidence, "getHeight"))
            confidence = _invoke(confidence, "getBuffer")
    except Exception:
        pass

    pixels = jarray(jint)(mask_width * mask_height)
    buffer_name = str(confidence.getClass().getName())
    is_byte_buffer = "ByteBuffer" in buffer_name
    for index in range(mask_width * mask_height):
        if is_byte_buffer:
            score = float(confidence.getFloat(index * 4))
        else:
            score = float(confidence.get(index))
        alpha = max(0, min(255, int(score * 255.0)))
        color = (alpha << 24) | 0x00FFFFFF
        if color >= 0x80000000:
            color -= 0x100000000
        pixels[index] = color

    mask_bitmap = Bitmap.createBitmap(mask_width, mask_height, BitmapConfig.ARGB_8888)
    mask_bitmap.setPixels(pixels, 0, mask_width, 0, 0, mask_width, mask_height)
    if mask_width == int(width) and mask_height == int(height):
        return mask_bitmap

    # Resize a lower-resolution mask to the source dimensions before compositing.
    Matrix = jclass("android.graphics.Matrix")
    matrix = Matrix()
    matrix.setScale(float(width) / mask_width, float(height) / mask_height)
    scaled = Bitmap.createBitmap(mask_bitmap, 0, 0, mask_width, mask_height, matrix, True)
    if scaled is not mask_bitmap and not mask_bitmap.isRecycled():
        mask_bitmap.recycle()
    return scaled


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
