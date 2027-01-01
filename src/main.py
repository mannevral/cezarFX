import struct
import threading
import traceback
from collections import OrderedDict

from java import dynamic_proxy, jclass, jfloat, jshort

from android_utils import OnClickListener, run_on_ui_thread
from base_plugin import BasePlugin
from hook_utils import get_private_field, set_private_field

PHOTO_VIEWER = "org.telegram.ui.PhotoViewer"
EDIT_STATE = "org.telegram.messenger.MediaController$MediaEditState"
FILTER_SHADERS = "org.telegram.ui.Components.FilterShaders"
EDIT_MODE_NONE = 0
EDIT_MODE_FILTER = 2
SELECT_TYPE_AVATAR = 1
SELECT_TYPE_STICKER = 11
BUTTON_TAG = "cezar_image_fx"
CHANNEL_URL = "https://t.me/cezarurod"


def call_private(obj, name, *args):
    for method in obj.getClass().getDeclaredMethods():
        if str(method.getName()) == name and len(method.getParameterTypes()) == len(args):
            method.setAccessible(True)
            return method.invoke(obj, *args)
    raise RuntimeError("в этой сборке нет метода " + name)


AudioVisualizerDelegate = jclass("org.telegram.ui.Components.VideoPlayer$AudioVisualizerDelegate")
ByteOrder = jclass("java.nio.ByteOrder")


class _NoopAudioVisualizer(dynamic_proxy(AudioVisualizerDelegate)):
    def onVisualizerUpdate(self, playing, animate, values):
        pass

    def needUpdate(self):
        return False


class _LiveAudioProcessor:
    def __init__(self, plugin):
        self.plugin = plugin
        self.sample_rate = 0
        self.channels = 0
        self.encoding = 0
        self.chain = ()
        self.processor = None

    def flush(self, sample_rate, channel_count, encoding):
        self.sample_rate = int(sample_rate)
        self.channels = int(channel_count)
        self.encoding = int(encoding)
        self.chain = ()
        self.processor = None
        self.plugin.log("Live Audio FX PCM: %d Hz, %d ch, encoding %d" %
                        (self.sample_rate, self.channels, self.encoding))

    def handle_buffer(self, buffer):
        try:
            chain = self.plugin._live_audio_chain()
            if chain != self.chain:
                self.chain = chain
                self.processor = (self.plugin.audio_fx.AudioStreamProcessor(
                    chain, self.sample_rate, self.channels, realtime=True, voice_buffering=True)
                    if chain and self.sample_rate >= 8000 and self.channels in (1, 2) else None)
            if self.processor is None or buffer is None:
                return
            buffer.order(ByteOrder.LITTLE_ENDIAN)
            start, end = int(buffer.position()), int(buffer.limit())
            if self.encoding == 2:
                count = (end - start) // 2
                if count <= 0:
                    return
                samples = [int(buffer.getShort(start + index * 2)) for index in range(count)]
                pcm = struct.pack("<%dh" % count, *samples)
                processed = struct.unpack("<%dh" % count, self.processor.process_pcm(pcm))
                for index, value in enumerate(processed):
                    buffer.putShort(start + index * 2, jshort(value))
            elif self.encoding == 4:
                count = (end - start) // 4
                if count <= 0:
                    return
                samples = [max(-32768, min(32767, int(buffer.getFloat(start + index * 4) * 32767.0)))
                           for index in range(count)]
                pcm = struct.pack("<%dh" % count, *samples)
                processed = struct.unpack("<%dh" % count, self.processor.process_pcm(pcm))
                for index, value in enumerate(processed):
                    buffer.putFloat(start + index * 4, jfloat(value / 32768.0))
        except Exception:
            self.plugin.log("Live Audio FX failed: " + traceback.format_exc())


class CezarImageFx(BasePlugin):

    def on_plugin_load(self):
        # imported here: they resolve Android classes
        import editor
        import menu
        import video
        self.editor = editor
        self.menu_module = menu
        self.video = video
        self.audio_fx = video.audio_fx
        self.audio_sessions = {}
        self.audio_pending = {}
        self.audio_active_pending = None
        self.live_audio_visualizer = _NoopAudioVisualizer()
        self.live_audio_processor = _LiveAudioProcessor(self)
        self.menu_multi = {}
        self.active_menu = None
        self.menu_reopen_generation = 0
        self.audio_chain_overrides = {}
        self.portrait_cache = OrderedDict()
        self.portrait_generation = {}
        self.portrait_masks = {}
        self.portrait_settings = {}
        self.portrait_requests = {}
        self.portrait_worker_active = set()
        self.portrait_lock = threading.Lock()
        self.frames = video.FrameHook(self.log, self._video_failed)
        self.viewer = None
        self.records = {}
        self.buttons = []           # (viewer, button)
        self.busy = False
        self.alive = True
        self.swapped = []

        viewer = jclass(PHOTO_VIEWER)
        state = jclass(EDIT_STATE)
        hooks = (
            (viewer, "setImageIndex", dict(before=self._before_prepare_player,
                                           after=self._after_set_index)),
            (viewer, "preparePlayer", dict(before=self._before_prepare_player)),
            (jclass("org.telegram.ui.Components.VideoPlayer"), "ensurePlayerCreated",
             dict(before=self._before_video_player_create)),
            (jclass("org.telegram.ui.Components.VideoPlayer$VisualizerBufferSink"), "flush",
             dict(after=self._after_live_audio_flush)),
            (jclass("org.telegram.ui.Components.VideoPlayer$VisualizerBufferSink"), "handleBuffer",
             dict(before=self._before_live_audio_buffer)),
            (viewer, "switchToEditMode", dict(before=self._before_edit_mode,
                                              after=self._after_edit_mode)),
            (state, "reset", dict(before=self._before_reset)),
            (state, "resetEdit", dict(before=self._before_reset)),
            (jclass(FILTER_SHADERS), "drawBlurPass", dict(after=self.frames.after_blur_pass)),
            (jclass("org.telegram.messenger.MediaController"), "convertVideo",
             dict(before=self._before_convert_video, after=self._after_convert_video)),
            (jclass("org.telegram.messenger.video.AudioRecoder"), "mix",
             dict(after=self._after_audio_mix)),
            (jclass("org.telegram.messenger.video.AudioRecoder"), "release",
             dict(after=self._after_audio_release)),
        )
        for clazz, name, callbacks in hooks:
            if not self.hook_all_methods(clazz, name, **callbacks):
                self.log("hook failed: " + name)
            else:
                self.log("hooked " + name)
        try:
            editor.cleanup()
        except Exception:
            self.log(traceback.format_exc())

    def on_plugin_unload(self):
        self.alive = False
        self.frames.active = False
        self.portrait_cache.clear()
        for mask in self.portrait_masks.values():
            if mask is not None and not mask.isRecycled():
                mask.recycle()
        with self.portrait_lock:
            self.portrait_requests.clear()
        self.portrait_masks.clear()
        self.portrait_settings.clear()
        self.portrait_generation.clear()
        buttons, self.buttons = self.buttons, []

        def remove():
            for _viewer, button in buttons:
                parent = button.getParent()
                if parent is not None:
                    parent.removeView(button)

        run_on_ui_thread(remove)

    # ---- settings (Plugins -> ČEZAR Image FX) ----

    def create_settings(self):
        from ui.settings import Header, Text
        return [
            Header("ČEZAR"),
            Text(text="Канал ČEZAR", subtext="t.me/cezarurod", icon="msg_channel", accent=True,
                 on_click=lambda *_: self._open_channel()),
        ]

    def _open_channel(self):
        try:
            from client_utils import get_last_fragment
            fragment = get_last_fragment()
            context = fragment.getParentActivity() if fragment is not None else None
            if context is None:
                context = jclass("org.telegram.messenger.ApplicationLoader").applicationContext
            # the app's own link opener: a t.me link opens inside Telegram
            jclass("org.telegram.messenger.browser.Browser").openUrl(context, CHANNEL_URL)
        except Exception:
            self.log(traceback.format_exc())

    # ---- hooks ----

    def _before_prepare_player(self, param):
        self.viewer = param.thisObject
        try:
            player = get_private_field(param.thisObject, "videoPlayer")
            if player is not None:
                self._attach_live_audio(player)
        except Exception:
            self.log("Live Audio FX attach failed: " + traceback.format_exc())

    def _before_video_player_create(self, param):
        try:
            viewer = self.viewer
            if viewer is None:
                return
            player = get_private_field(viewer, "videoPlayer")
            if player is not None and int(jclass("java.lang.System").identityHashCode(player)) == int(
                    jclass("java.lang.System").identityHashCode(param.thisObject)):
                self._attach_live_audio(player)
        except Exception:
            self.log("Live Audio FX player hook failed: " + traceback.format_exc())

    def _attach_live_audio(self, player):
        try:
            if get_private_field(player, "player") is not None:
                return
            player.setAudioVisualizerDelegate(self.live_audio_visualizer)
        except Exception:
            self.log("Live Audio FX listener unavailable: " + traceback.format_exc())

    def _after_live_audio_flush(self, param):
        try:
            self.live_audio_processor.flush(param.args[0], param.args[1], param.args[2])
        except Exception:
            self.log("Live Audio FX format hook failed: " + traceback.format_exc())

    def _before_live_audio_buffer(self, param):
        try:
            if param.args:
                self.live_audio_processor.handle_buffer(param.args[0])
        except Exception:
            self.log("Live Audio FX buffer hook failed: " + traceback.format_exc())

    def _live_audio_chain(self):
        viewer = self.viewer
        if viewer is None:
            return ()
        entry = self._current_entry(viewer)
        if entry is None or not self._is_video(entry):
            return ()
        key = self.editor.key_of(entry)
        edit_state = get_private_field(viewer, "editState")
        state = (get_private_field(edit_state, "savedFilterState") if edit_state is not None else None)
        state = state or entry.savedFilterState
        return self.audio_chain_overrides.get(key, self.video.audio_chain_of(state))

    def _after_set_index(self, param):
        viewer = param.thisObject
        self.viewer = viewer
        self._update_button(viewer)

    def _before_edit_mode(self, param):
        """Re-opening "adjust" reloads the original file; give it the effect output instead."""
        self.swapped.append(None)
        if int(param.args[0]) != EDIT_MODE_FILTER:
            return
        entry = self._current_entry(param.thisObject)
        if entry is None or entry.savedFilterState is None:
            return
        record = self.records.get(self.editor.key_of(entry))
        if record is None or record.master is None:
            return
        self.swapped[-1] = (entry, entry.path, entry.orientation, entry.invert)
        entry.path = record.master
        entry.orientation = 0
        entry.invert = 0

    def _after_edit_mode(self, param):
        if int(param.args[0]) == EDIT_MODE_NONE:
            # "adjust" leaves its own delegate on the video: put the saved one back
            viewer = param.thisObject
            run_on_ui_thread(lambda: self._reattach_video(viewer), 450)
        saved = self.swapped.pop() if self.swapped else None
        if saved is not None:
            entry, path, orientation, invert = saved
            entry.path = path
            entry.orientation = orientation
            entry.invert = invert

    def _before_reset(self, param):
        # the app discards all edits (photo unselected, picker closed)
        entry = param.thisObject
        if isinstance(entry, jclass("org.telegram.messenger.MediaController$PhotoEntry")):
            entry_key = self.editor.key_of(entry)
            record = self.records.pop(entry_key, None)
            self.menu_multi.pop(entry_key, None)
            self.audio_chain_overrides.pop(entry_key, None)
            self.portrait_generation.pop(entry_key, None)
            self.portrait_settings.pop(entry_key, None)
            with self.portrait_lock:
                self.portrait_requests.pop(entry_key, None)
            mask = self.portrait_masks.pop(entry_key, None)
            if mask is not None and not mask.isRecycled():
                mask.recycle()
            for cache_key in [key for key in self.portrait_cache if key[0] == entry_key]:
                self.portrait_cache.pop(cache_key, None)
            if record is not None and record.hd_before is not None:
                entry.highQuality = record.hd_before

    def _thread_id(self):
        return int(jclass("java.lang.Thread").currentThread().getId())

    def _before_convert_video(self, param):
        try:
            self.audio_active_pending = None
            if not param.args:
                return
            message = param.args[0]
            info = get_private_field(message, "videoEditedInfo")
            state = get_private_field(info, "filterState") if info is not None else None
            chain = self.video.audio_chain_of(state)
            if not chain and self.viewer is not None:
                current_entry = self._current_entry(self.viewer)
                if current_entry is not None:
                    current_key = self.editor.key_of(current_entry)
                    original_path = get_private_field(info, "originalPath")
                    if original_path is not None and str(original_path) == str(current_entry.path):
                        chain = self.audio_chain_overrides.get(current_key, ())
            if not chain or bool(get_private_field(info, "muted")):
                return
            volume = float(get_private_field(info, "volume"))
            sounds = get_private_field(info, "mixedSoundInfos")
            forced = abs(volume - 1.0) < 0.001 and (sounds is None or sounds.isEmpty())
            gain = 1.0
            if forced:
                # A tiny temporary attenuation makes Telegram decode/re-encode the
                # source audio instead of copying AAC packets unchanged. The PCM hook
                # restores this gain before applying the selected effect chain.
                set_private_field(info, "volume", jfloat(0.998))
                gain = 1.0 / 0.998
            pending = {
                "chain": chain, "gain": gain, "info": info,
                "original_volume": volume if forced else None,
            }
            self.audio_pending[self._thread_id()] = pending
            self.audio_active_pending = pending
        except Exception:
            self.log(traceback.format_exc())

    def _after_convert_video(self, param):
        pending = self.audio_pending.pop(self._thread_id(), None)
        if pending is not None and pending["original_volume"] is not None:
            try:
                set_private_field(pending["info"], "volume", jfloat(pending["original_volume"]))
            except Exception:
                self.log(traceback.format_exc())

    def _after_audio_mix(self, param):
        try:
            recorder = param.thisObject
            identity = int(jclass("java.lang.System").identityHashCode(recorder))
            processor = self.audio_sessions.get(identity)
            if processor is None:
                pending = self.audio_pending.get(self._thread_id()) or self.audio_active_pending
                if not pending:
                    return
                sample_rate = int(get_private_field(recorder, "sampleRate"))
                channels = int(get_private_field(recorder, "channelCount"))
                processor = self.audio_fx.AudioStreamProcessor(
                    pending["chain"], sample_rate, channels, realtime=True)
                processor.input_gain = pending["gain"]
                self.audio_sessions[identity] = processor
                self.log("Audio FX PCM active: %s @ %d Hz / %d ch" %
                         (pending["chain"], sample_rate, channels))
            buffer = next((arg for arg in param.args
                           if hasattr(arg, "position") and hasattr(arg, "get")
                           and hasattr(arg, "put")), None)
            if buffer is None:
                self.log("Audio FX: AudioRecoder.mix не передал ByteBuffer")
                return
            count = int(buffer.position())
            if count <= 0:
                count = int(buffer.limit())
            if count <= 0:
                self.log("Audio FX: пустой PCM-буфер в mix")
                return
            # AudioRecoder.mix exposes signed 16-bit PCM in a ByteBuffer.
            # Its position/limit are byte offsets, not sample counts.
            buffer.order(ByteOrder.LITTLE_ENDIAN)
            byte_count = count - (count % 2)
            sample_count = byte_count // 2
            if sample_count <= 0:
                return
            samples = [int(buffer.getShort(index * 2)) for index in range(sample_count)]
            pcm = struct.pack("<%dh" % sample_count, *samples)
            processed = processor.process_pcm(pcm)
            values = struct.unpack("<%dh" % sample_count, processed)
            for index, value in enumerate(values):
                buffer.putShort(index * 2, jshort(value))
        except Exception:
            self.log("Audio FX PCM hook failed:\\n" + traceback.format_exc())

    def _after_audio_release(self, param):
        try:
            identity = int(jclass("java.lang.System").identityHashCode(param.thisObject))
            self.audio_sessions.pop(identity, None)
            if not self.audio_sessions:
                self.audio_active_pending = None
                self.audio_pending.clear()
        except Exception:
            self.log(traceback.format_exc())

    # ---- button ----

    def _current_entry(self, viewer):
        photos = get_private_field(viewer, "imagesArrLocals")
        index = get_private_field(viewer, "currentIndex")
        if photos is None or index is None or index < 0 or index >= photos.size():
            return None
        entry = photos.get(index)
        if not isinstance(entry, jclass("org.telegram.messenger.MediaController$PhotoEntry")):
            return None
        return entry

    def _is_video(self, entry):
        return bool(entry.isVideo) and not call_private(entry, "isLivePhoto")

    def _active_effect(self, entry):
        if self._is_video(entry):
            return self.video.effect_of(entry.savedFilterState)
        record = self.records.get(self.editor.key_of(entry))
        if record is None or entry.filterPath is None:
            return None
        return record.effect

    def _label(self):
        """The two-line "ČEZAR / FX" icon, drawn in white."""
        AndroidUtilities = jclass("org.telegram.messenger.AndroidUtilities")
        Bitmap = jclass("android.graphics.Bitmap")
        Paint = jclass("android.graphics.Paint")
        dp = AndroidUtilities.dp
        width, height = dp(40), dp(26)
        bitmap = Bitmap.createBitmap(width, height, jclass("android.graphics.Bitmap$Config").ARGB_8888)
        canvas = jclass("android.graphics.Canvas")(bitmap)
        paint = Paint(Paint.ANTI_ALIAS_FLAG)
        paint.setColor(-1)
        paint.setTypeface(AndroidUtilities.bold())
        paint.setTextAlign(jclass("android.graphics.Paint$Align").CENTER)
        paint.setTextSize(jfloat(dp(10)))
        canvas.drawText("ČEZAR", jfloat(width / 2), jfloat(dp(10)), paint)
        paint.setTextSize(jfloat(dp(13)))
        canvas.drawText("FX", jfloat(width / 2), jfloat(dp(24)), paint)
        return bitmap

    def _button_for(self, viewer):
        layout = get_private_field(viewer, "itemsLayout")
        if layout is None:
            return None
        button = layout.findViewWithTag(BUTTON_TAG)
        if button is not None:
            return button

        AndroidUtilities = jclass("org.telegram.messenger.AndroidUtilities")
        Theme = jclass("org.telegram.ui.ActionBar.Theme")
        Params = jclass("android.widget.LinearLayout$LayoutParams")
        dp = AndroidUtilities.dp

        # Must be an ImageView like its neighbours. itemsLayout has its own onMeasure,
        # so a child with a text baseline (TextView) crashes LinearLayout.onLayout.
        button = jclass("android.widget.ImageView")(layout.getContext())
        button.setTag(BUTTON_TAG)
        button.setScaleType(jclass("android.widget.ImageView$ScaleType").CENTER)
        button.setImageBitmap(self._label())
        button.setContentDescription("ČEZAR FX")
        button.setBackground(Theme.createInsetRoundRectDrawable(0x10FFFFFF, dp(22), dp(4), dp(6)))
        button.setOnClickListener(OnClickListener(lambda *_: self._open_menu(viewer)))
        layout.addView(button, Params(dp(48), dp(48)))
        self.buttons.append((viewer, button))
        return button

    def _update_button(self, viewer):
        if not self.alive:
            return
        button = self._button_for(viewer)
        if button is None:
            return
        entry = self._current_entry(viewer)
        tune = get_private_field(viewer, "tuneItem")
        send_type = get_private_field(viewer, "sendPhotoType")
        # shown exactly where the stock photo tools are shown
        visible = (entry is not None and tune is not None and tune.getTag() is not None
                   and send_type not in (SELECT_TYPE_AVATAR, SELECT_TYPE_STICKER))
        button.setVisibility(0 if visible else 8)
        if visible:
            active = self._active_effect(entry) is not None
            if self._is_video(entry):
                entry_key = self.editor.key_of(entry)
                active_audio = self.audio_chain_overrides.get(
                    entry_key, self.video.audio_chain_of(entry.savedFilterState))
                active = active or bool(active_audio)
            self._tint(button, active)

    def _tint(self, button, active):
        Theme = jclass("org.telegram.ui.ActionBar.Theme")
        if active:
            button.setColorFilter(Theme.getColor(Theme.key_chat_editMediaButton))
        else:
            button.clearColorFilter()

    def _open_menu(self, viewer):
        try:
            entry = self._current_entry(viewer)
            if entry is None or self.busy or get_private_field(viewer, "currentEditMode") != EDIT_MODE_NONE:
                return
            if call_private(entry, "isLivePhoto") and not entry.isUnalivePhoto():
                self._error(viewer, "Сначала выключите Live: эффект применяется к неподвижному фото")
                return
            self.viewer = viewer
            record = self.records.get(self.editor.key_of(entry))
            is_video = self._is_video(entry)
            edit_state = get_private_field(viewer, "editState") if is_video else None
            video_state = ((get_private_field(edit_state, "savedFilterState") if edit_state is not None else None)
                           or entry.savedFilterState) if is_video else None
            max_chain_steps = (2 if video_state is not None and int(video_state.blurType) != 0
                               else 4) if is_video else 999
            active_chain = (self.video.chain_of(video_state) if is_video else
                            record.chain if record is not None and record.chain else
                            ((record.effect, 1),) if record is not None and record.effect else ())
            entry_key = self.editor.key_of(entry)
            active_audio_chain = (self.audio_chain_overrides.get(
                entry_key, self.video.audio_chain_of(video_state)) if is_video else ())
            active_effect = self._active_effect(entry)
            saved_portrait = self.portrait_settings.get(entry_key)
            if saved_portrait is not None:
                portrait_mode, portrait_strength = saved_portrait
            elif active_effect and active_effect.startswith("portrait_ai:"):
                portrait_mode, portrait_strength = "ai", float(active_effect.split(":", 1)[1])
            elif active_effect and active_effect.startswith("portrait:"):
                portrait_mode, portrait_strength = "lite", float(active_effect.split(":", 1)[1])
            else:
                portrait_mode, portrait_strength = "lite", 0.65
            menu = self.menu_module.FxMenu(
                get_private_field(viewer, "containerView"), self._button_for(viewer),
                active_effect,
                lambda effect_id: self._start(viewer, effect_id),
                is_video=is_video,
                active_chain=active_chain,
                on_pick_chain=lambda chain: self._start(viewer, chain),
                active_audio_chain=active_audio_chain,
                on_pick_audio_chain=lambda chain: self._apply_video_audio_chain(viewer, entry, chain),
                max_chain_steps=max_chain_steps,
                multi=self.menu_multi.get(entry_key, False),
                on_toggle_multi=lambda enabled: self._set_menu_multi(viewer, entry_key, enabled),
                portrait_mode=portrait_mode, portrait_strength=portrait_strength,
                on_portrait_preview=lambda strength, mode: self._preview_portrait(viewer, entry, strength, mode),
                on_portrait_apply=lambda strength, mode: self._apply_portrait(viewer, entry, strength, mode),
                on_portrait_cancel=lambda: self._restore_portrait_preview(viewer, entry),
                on_portrait_unavailable=lambda: self._error(viewer,
                    "AI Portrait недоступен в этой сборке ExteraGram: не найдена библиотека ML Kit."))
            self.active_menu = menu
            menu.show()
        except Exception as error:
            self.log(traceback.format_exc())
            self._error(viewer, "ČEZAR FX: %s" % error)

    def _preview_portrait(self, viewer, entry, strength, mode="lite"):
        entry_key = self.editor.key_of(entry)
        amount = max(0.0, min(1.0, float(strength)))
        mode = "ai" if mode == "ai" else "lite"
        self.portrait_settings[entry_key] = (mode, amount)
        generation = self.portrait_generation.get(entry_key, 0) + 1
        self.portrait_generation[entry_key] = generation
        cache_key = (entry_key, mode, int(round(amount * 100)))
        cached = self.portrait_cache.get(cache_key)
        if cached is not None:
            self.portrait_cache.move_to_end(cache_key)
            with self.portrait_lock:
                self.portrait_requests.pop(entry_key, None)
            self._display_portrait_preview(viewer, entry, cached)
            return

        with self.portrait_lock:
            self.portrait_requests[entry_key] = (generation, amount, mode, viewer, entry)
            if entry_key in self.portrait_worker_active:
                return
            self.portrait_worker_active.add(entry_key)

        def work():
            restart = False
            try:
                while self.alive:
                    with self.portrait_lock:
                        request = self.portrait_requests.pop(entry_key, None)
                    if request is None:
                        break
                    requested_generation, requested_amount, requested_mode, requested_viewer, requested_entry = request
                    requested_key = (entry_key, requested_mode, int(round(requested_amount * 100)))
                    bitmap = self.portrait_cache.get(requested_key)
                    owned_bitmap = bitmap is None
                    failure = None
                    try:
                        if bitmap is None:
                            record = self.records.get(entry_key)
                            mask = self.portrait_masks.get(entry_key) if requested_mode == "ai" else None
                            bitmap, mask = self.editor.render_portrait_preview(
                                requested_entry, record, requested_amount, requested_mode, mask)
                            if mask is not None and requested_mode == "ai" and self.portrait_masks.get(entry_key) is None:
                                self.portrait_masks[entry_key] = mask
                    except BaseException as error:
                        failure = str(error) or type(error).__name__
                        self.log(traceback.format_exc())

                    current = (self.alive and
                               self.portrait_generation.get(entry_key) == requested_generation)
                    if failure is not None:
                        if current:
                            message = ("AI Portrait: " if requested_mode == "ai" else "Portrait Lite: ") + failure
                            run_on_ui_thread(lambda v=requested_viewer, msg=message: self._error(v, msg))
                        continue
                    if current and bitmap is not None:
                        if owned_bitmap:
                            self.portrait_cache[requested_key] = bitmap
                            self.portrait_cache.move_to_end(requested_key)
                            while len(self.portrait_cache) > 5:
                                self.portrait_cache.popitem(last=False)
                        run_on_ui_thread(lambda v=requested_viewer, e=requested_entry, image=bitmap:
                                         self._display_portrait_preview(v, e, image))
                    elif owned_bitmap and bitmap is not None and not bitmap.isRecycled():
                        bitmap.recycle()
            finally:
                with self.portrait_lock:
                    self.portrait_worker_active.discard(entry_key)
                    if self.alive and entry_key in self.portrait_requests:
                        self.portrait_worker_active.add(entry_key)
                        restart = True
                if restart:
                    threading.Thread(target=work, name="cezar-portrait-preview", daemon=True).start()

        threading.Thread(target=work, name="cezar-portrait-preview", daemon=True).start()

    def _display_portrait_preview(self, viewer, entry, bitmap):
        current = self._current_entry(viewer)
        if current is None or self.editor.key_of(current) != self.editor.key_of(entry):
            return
        center = viewer.centerImage
        set_private_field(viewer, "ignoreDidSetImage", True)
        center.setImageBitmap(bitmap)
        center.setOrientation(0, True)
        set_private_field(viewer, "ignoreDidSetImage", False)
        blur = get_private_field(viewer, "centerBlur")
        if blur is not None:
            blur.destroy()
        container = get_private_field(viewer, "containerView")
        container.requestLayout()
        container.invalidate()

    def _apply_portrait(self, viewer, entry, strength, mode="lite"):
        entry_key = self.editor.key_of(entry)
        amount = max(0.0, min(1.0, float(strength)))
        mode = "ai" if mode == "ai" else "lite"
        self.portrait_settings[entry_key] = (mode, amount)
        self.portrait_generation[entry_key] = self.portrait_generation.get(entry_key, 0) + 1
        effect_id = ("portrait_ai:" if mode == "ai" else "portrait:") + "%.2f" % amount
        self._start(viewer, effect_id)

    def _restore_portrait_preview(self, viewer, entry):
        entry_key = self.editor.key_of(entry)
        self.portrait_generation[entry_key] = self.portrait_generation.get(entry_key, 0) + 1
        record = self.records.get(entry_key)
        path = (entry.filterPath if entry.filterPath is not None else str(entry.path))
        bitmap = None
        try:
            bitmap = self.editor._load(path, 1280)
            self._display_portrait_preview(viewer, entry, bitmap)
        except Exception:
            self.log(traceback.format_exc())
        finally:
            # The ImageReceiver retains the bitmap; it is not owned by the cache.
            pass

    def _set_menu_multi(self, viewer, entry_key, enabled):
        self.menu_multi[entry_key] = bool(enabled)
        self.menu_reopen_generation += 1
        generation = self.menu_reopen_generation
        old_menu, self.active_menu = self.active_menu, None
        try:
            if old_menu is not None:
                old_menu.options.dismiss()
        except Exception:
            self.log("old FX menu dismiss failed: " + traceback.format_exc())

        # ItemOptions uses a popup plus a swipe-back foreground. Wait for the
        # dismissal animation to finish before creating the replacement popup.
        def reopen():
            if not self.alive or generation != self.menu_reopen_generation:
                return
            self._open_menu(viewer)

        run_on_ui_thread(reopen, 350)

    def _error(self, viewer, text):
        try:
            factory = jclass("org.telegram.ui.Components.BulletinFactory")
            Dark = jclass("org.telegram.ui.Stories.DarkThemeResourceProvider")
            factory.of(get_private_field(viewer, "containerView"), Dark()).createErrorBulletin(text).show()
        except Exception:
            self.log(traceback.format_exc())

    # ---- processing ----

    def _spinner(self, viewer, neural=False):
        container = get_private_field(viewer, "containerView")
        context = container.getContext()
        FrameLayout = jclass("android.widget.FrameLayout")
        Params = jclass("android.widget.FrameLayout$LayoutParams")
        overlay = FrameLayout(context)
        overlay.setBackgroundColor(0x66000000)
        overlay.setClickable(True)      # no "send" while the picture is being processed
        overlay.addView(jclass("android.widget.ProgressBar")(context), Params(-2, -2, 17))
        if neural:
            self._progress_label(overlay, context, Params)
        container.addView(overlay, Params(-1, -1))
        return overlay

    def _progress_label(self, overlay, context, Params):
        """Text under the spinner, tap to cancel, screen kept on."""
        label = jclass("android.widget.TextView")(context)
        label.setTextColor(-1)
        label.setGravity(17)
        label.setText("Нейросеть готовится…\nнажмите, чтобы отменить")
        params = Params(-2, -2, 17)
        params.topMargin = int(jclass("org.telegram.messenger.AndroidUtilities").dp(96))
        overlay.addView(label, params)
        overlay.setKeepScreenOn(True)
        overlay.setOnClickListener(OnClickListener(lambda *_: self.cancel.set()))
        self.progress_label = label

    def _progress(self, overlay, done, total):
        """Worker thread, between tiles. False stops the network."""
        if not self.alive or self.cancel.is_set() or not overlay.isAttachedToWindow():
            return False
        label = self.progress_label
        text = "Нейросеть: %d%%\nнажмите, чтобы отменить" % (100 * done // total)
        run_on_ui_thread(lambda: label.setText(text))
        return True

    def _start(self, viewer, effect_id):
        overlay = None
        try:
            entry = self._current_entry(viewer)
            if entry is None or self.busy:
                return
            is_chain = isinstance(effect_id, (tuple, list))
            chain = tuple((str(item[0]), max(1, min(12, int(item[1]))))
                          for item in effect_id) if is_chain else ()
            if is_chain and not chain:
                return
            if is_chain and self._is_video(entry):
                self._apply_video(viewer, entry, chain)
                return
            if not is_chain and self._active_effect(entry) == effect_id:
                return
            if self._is_video(entry):
                self._apply_video(viewer, entry, effect_id)
                return
            if call_private(viewer, "hasAnimatedMediaEntities"):
                self._error(viewer, "На фото есть анимированные стикеры: уберите их, примените эффект и добавьте снова")
                return
            key = self.editor.key_of(entry)
            record = self.records.get(key)
            if record is None or entry.filterPath is None:
                if effect_id is None:
                    return
                record = self.editor.Record(entry)
            clone = entry.clone()
            if (any(self._upscales(item[0]) for item in chain) if is_chain
                    else self._upscales(effect_id)):
                high_quality = True     # without HD the app shrinks the photo back to 1280
            elif record.hd_before is not None:
                high_quality = record.hd_before
            else:
                high_quality = bool(entry.isHighQuality())
            neural = (any(item[0].startswith(("neural:", "portrait_ai:")) for item in chain) if is_chain
                      else effect_id is not None and effect_id.startswith(("neural:", "portrait_ai:")))
            portrait_mask = (self.portrait_masks.get(key)
                             if (any(item[0].startswith("portrait_ai:") for item in chain)
                                 if is_chain else effect_id is not None and effect_id.startswith("portrait_ai:"))
                             else None)
            self.cancel = threading.Event()
            overlay = self._spinner(viewer, neural)
            progress = (lambda done, total: self._progress(overlay, done, total)) if neural else None
            self.busy = True
        except Exception as error:
            self.log(traceback.format_exc())
            self._error(viewer, "ČEZAR FX: %s" % error)
            return

        def work():
            result = failure = None
            try:
                if effect_id is None:
                    result = self.editor.render_removal(clone, record, high_quality)
                else:
                    result = self.editor.render(clone, record, effect_id, high_quality, progress,
                                                portrait_mask=portrait_mask)
            except BaseException as error:      # includes java.lang.OutOfMemoryError
                if type(error).__name__ == "Cancelled":
                    failure = ""
                else:
                    failure = str(error) or type(error).__name__
                    self.log(traceback.format_exc())
            run_on_ui_thread(lambda: self._finish(viewer, overlay, entry, key, record,
                                                  chain if is_chain else effect_id, result, failure))

        threading.Thread(target=work, name="cezar-fx", daemon=True).start()

    def _check_video_editable(self, viewer):
        if (get_private_field(viewer, "bitrate") == -2
                or not get_private_field(viewer, "videoConvertSupported")):
            self._error(viewer, "ČEZAR FX: видео не перекодируется. Смените качество с «Оригинал»")
            return False
        if call_private(viewer, "getCurrentVideoEditedInfo") is None:
            self._error(viewer, "ČEZAR FX: видео ещё загружается, попробуйте через секунду")
            return False
        view = get_private_field(viewer, "videoTextureView")
        if not isinstance(view, jclass("org.telegram.ui.Components.VideoEditTextureView")):
            self._error(viewer, "ČEZAR FX: это видео нельзя редактировать")
            return False
        return True

    def _commit_video_state(self, viewer, entry, state, label):
        edit_state = get_private_field(viewer, "editState")
        entry.savedFilterState = state
        set_private_field(edit_state, "savedFilterState", state)
        entry.isFiltered = state is not None
        self.video.show_in_editor(get_private_field(viewer, "videoTextureView"), state)
        call_private(viewer, "updateVideoInfo")
        entry.editedInfo = call_private(viewer, "getCurrentVideoEditedInfo")
        self._select_current(viewer)
        self._update_button(viewer)
        self.log(label)

    def _apply_video(self, viewer, entry, chain):
        """Apply one or two ordered visual effects to every rendered video frame."""
        if not self._check_video_editable(viewer):
            return
        if isinstance(chain, str):
            chain = ((chain, 1),)
        try:
            normalized = tuple((str(effect), max(1, min(12, int(repeat))))
                               for effect, repeat in chain)
            if len(normalized) > self.video.MAX_CHAIN_STEPS:
                raise ValueError("видео поддерживает максимум четыре эффекта в цепочке")
            edit_state = get_private_field(viewer, "editState")
            current = get_private_field(edit_state, "savedFilterState") or entry.savedFilterState
            state = self.video.with_chain(current, normalized)
            self._commit_video_state(viewer, entry, state, "video visual chain: " + str(normalized or "removed"))
        except Exception as error:
            self.log(traceback.format_exc())
            self._error(viewer, "ČEZAR FX: " + str(error))

    def _apply_video_audio_chain(self, viewer, entry, chain):
        """Attach Audio FX metadata to the same serialized edit state used by export."""
        if not self._check_video_editable(viewer):
            return
        try:
            normalized = tuple((str(effect), max(1, min(12, int(repeat))))
                               for effect, repeat in chain)
            if len(normalized) > self.video.media_chain.MAX_AUDIO_CHAIN_STEPS:
                raise ValueError("Audio FX поддерживает максимум пять эффектов в цепочке")
            edit_state = get_private_field(viewer, "editState")
            current = get_private_field(edit_state, "savedFilterState") or entry.savedFilterState
            state = self.video.with_audio_chain(current, normalized)
            self.audio_chain_overrides[self.editor.key_of(entry)] = normalized
            self._commit_video_state(viewer, entry, state, "video Audio FX: " + str(normalized or "removed"))
        except Exception as error:
            self.log(traceback.format_exc())
            self._error(viewer, "Audio FX: " + str(error))

    def _reattach_video(self, viewer):
        try:
            if not self.alive or not call_private(viewer, "isVisible"):
                return
            entry = self._current_entry(viewer)
            if (entry is None or not self._is_video(entry) or self._active_effect(entry) is None
                    or get_private_field(viewer, "currentEditMode") != EDIT_MODE_NONE):
                return
            view = get_private_field(viewer, "videoTextureView")
            if view is not None:
                self.video.show_in_editor(view, entry.savedFilterState)
        except Exception:
            self.log(traceback.format_exc())

    def _video_failed(self, text):
        if self.alive and self.viewer is not None:
            self._error(self.viewer, "ČEZAR FX, видео без эффекта: " + text)

    def _select_current(self, viewer):
        """Same as after any stock edit: update the picker cell and select the item."""
        provider = get_private_field(viewer, "placeProvider")
        index = get_private_field(viewer, "currentIndex")
        if provider is not None and get_private_field(viewer, "sendPhotoType") in (0, 4):
            provider.updatePhotoAtIndex(index)
            if not provider.isPhotoChecked(index):
                call_private(viewer, "setPhotoChecked")

    def _finish(self, viewer, overlay, entry, key, record, effect_id, result, failure):
        self.busy = False
        try:
            parent = overlay.getParent()
            if parent is not None:
                parent.removeView(overlay)
            if failure == "":
                return                  # cancelled by the user: nothing to report
            if failure is not None:
                self._error(viewer, "ČEZAR FX: " + failure)
                return
            if not self.alive or not call_private(viewer, "isVisible"):
                # the editor was closed meanwhile: leave the photo as it was
                for path in (result.filter_path, result.image_path, result.thumb_path, result.master):
                    self.editor.delete(path)
                return
            self.editor.commit(entry, record, result, effect_id is None)
            final_effect = (effect_id[-1][0] if isinstance(effect_id, (tuple, list)) else effect_id)
            quality_effect = final_effect
            if isinstance(effect_id, (tuple, list)):
                quality_effect = next((item[0] for item in effect_id if self._upscales(item[0])),
                                      final_effect)
            self._set_quality(viewer, entry, record, quality_effect)
            if effect_id is None:
                self.records.pop(key, None)
            else:
                record.effect = final_effect
                record.chain = tuple(effect_id) if isinstance(effect_id, (tuple, list)) else ((effect_id, 1),)
                self.records[key] = record
            self.log("%s -> %s" % (effect_id or "removed", result.image_path or "original"))
            self._refresh(viewer, entry, result)
            if result.sizes is not None:
                self._report_upscale(viewer, *result.sizes, seconds=result.seconds)
        except Exception as error:
            self.log(traceback.format_exc())
            self._error(viewer, "ČEZAR FX: %s" % error)

    def _upscales(self, effect_id):
        return effect_id is not None and effect_id.split(":")[0] in ("upscale", "neural")

    def _set_quality(self, viewer, entry, record, effect_id):
        """The upscale turns HD on; any other choice puts the previous setting back."""
        if self._upscales(effect_id):
            if record.hd_before is None:
                record.hd_before = bool(entry.isHighQuality())
            entry.highQuality = True
        elif record.hd_before is not None:
            entry.highQuality, record.hd_before = record.hd_before, None
        else:
            return
        current = self._current_entry(viewer)
        button = get_private_field(viewer, "compressItem")
        if button is not None and current is not None \
                and self.editor.key_of(current) == self.editor.key_of(entry):
            button.setPhotoState(bool(entry.isHighQuality()))

    def _report_upscale(self, viewer, width, height, new_width, new_height, seconds=None):
        if seconds is not None:
            text = "AI Upscale за %.1f с: %d×%d → %d×%d" % (seconds, width, height,
                                                          new_width, new_height)
            if max(width, height) > 1280:
                text += " (сеть считала копию 1280 px)"
        elif (width, height) == (new_width, new_height):
            text = ("Фото уже %d×%d, больше Telegram не отправит: только очистка и резкость"
                    % (width, height))
        else:
            text = "Upscale: %d×%d → %d×%d, HD включён" % (width, height, new_width, new_height)
        try:
            factory = jclass("org.telegram.ui.Components.BulletinFactory")
            Dark = jclass("org.telegram.ui.Stories.DarkThemeResourceProvider")
            factory.of(get_private_field(viewer, "containerView"), Dark()) \
                .createSuccessBulletin(text).show()
        except Exception:
            self.log(traceback.format_exc())

    def _refresh(self, viewer, entry, result):
        current = self._current_entry(viewer)
        if current is None or self.editor.key_of(current) != self.editor.key_of(entry):
            return
        edit_state = get_private_field(viewer, "editState")
        if edit_state is not None:
            set_private_field(edit_state, "savedFilterState", entry.savedFilterState)
        set_private_field(viewer, "currentImagePath", result.filter_path or entry.path)

        container = get_private_field(viewer, "containerView")
        center = viewer.centerImage
        set_private_field(viewer, "ignoreDidSetImage", True)
        center.setImageBitmap(result.preview)
        center.setOrientation(0, True)
        set_private_field(viewer, "ignoreDidSetImage", False)
        blur = get_private_field(viewer, "centerBlur")
        if blur is not None:
            blur.destroy()
        container.requestLayout()
        container.invalidate()

        self._select_current(viewer)
        self._update_button(viewer)
