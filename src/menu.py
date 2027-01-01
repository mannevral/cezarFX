"""ČEZAR FX menu with single-pick and ordered multi-effect selection."""

from java import dynamic_proxy, jclass

from android_utils import R
from hook_utils import get_private_field

import filters
import audio_fx

ItemOptions = jclass("org.telegram.ui.Components.ItemOptions")
Dark = jclass("org.telegram.ui.Stories.DarkThemeResourceProvider")
AndroidUtilities = jclass("org.telegram.messenger.AndroidUtilities")
Gravity = jclass("android.view.Gravity")

LIST_HEIGHT_DP = 360
MAX_REPEAT = 12

SeekListener = jclass("android.widget.SeekBar$OnSeekBarChangeListener")


class _PortraitSeekListener(dynamic_proxy(SeekListener)):
    def __init__(self, label, value, on_preview, mode):
        super().__init__()
        self.label = label
        self.value = value
        self.on_preview = on_preview
        self.mode = mode

    def onProgressChanged(self, seek, progress, from_user):
        self.value[0] = max(0.0, min(1.0, float(progress) / 100.0))
        self.label.setText("BOKEH %.2f" % self.value[0])
        if from_user and self.on_preview is not None:
            self.on_preview(self.value[0], self.mode)

    def onStartTrackingTouch(self, seek):
        pass

    def onStopTrackingTouch(self, seek):
        pass


def _icon(name):
    try:
        return getattr(jclass("org.telegram.messenger.R$drawable"), name)
    except Exception:
        return 0


class FxMenu:

    def __init__(self, container, anchor, active_effect, on_pick, is_video=False,
                 active_chain=None, on_pick_chain=None,
                 active_audio_chain=None, on_pick_audio_chain=None,
                 max_chain_steps=None, multi=False, on_toggle_multi=None,
                 portrait_mode="lite", portrait_strength=0.65,
                 on_portrait_preview=None, on_portrait_apply=None,
                 on_portrait_cancel=None, on_portrait_unavailable=None):
        self.on_pick = on_pick
        self.on_pick_chain = on_pick_chain
        self.on_pick_audio_chain = on_pick_audio_chain
        self.audio_chain = [[key, max(1, min(MAX_REPEAT, int(repeat)))]
                            for key, repeat in (active_audio_chain or ())]
        self.audio_page = None
        self.active = active_effect
        self.active_profile, _, self.active_level = (active_effect or "").partition(":")
        self.portrait_mode = "ai" if portrait_mode == "ai" else "lite"
        try:
            self.portrait_strength = max(0.0, min(1.0, float(portrait_strength)))
        except (TypeError, ValueError):
            self.portrait_strength = 0.65
        self.portrait_page = None
        self.portrait_slider_page = None
        self.portrait_value = [self.portrait_strength]
        self.is_video = bool(is_video)
        self.max_chain_steps = int(max_chain_steps if max_chain_steps is not None
                                   else (4 if self.is_video else 999))
        self.multi = bool(multi)
        self.on_toggle_multi = on_toggle_multi
        self.container = container
        self.on_portrait_preview = on_portrait_preview
        self.on_portrait_apply = on_portrait_apply
        self.on_portrait_cancel = on_portrait_cancel
        self.on_portrait_unavailable = on_portrait_unavailable
        self.chain = []
        for effect_id, repeat in (active_chain or ()):
            if effect_id not in [step[0] for step in self.chain]:
                self.chain.append([effect_id, max(1, min(MAX_REPEAT, int(repeat)))])
        self.options = ItemOptions.makeOptions(container, Dark(), anchor, True)
        self.options.setGravity(Gravity.RIGHT)
        # Keep the popup open for stateful selections; commit/cancel rows dismiss explicitly.
        self.options.setDismissWithButtons(False)
        self.pages = {}
        self.options.addChecked(active_effect is None and not self.chain, "ORIGINAL",
                                R(lambda: self._pick(None)))
        self.options.addGap()
        self.options.addChecked(self.multi, "Мультивыбор", R(self._toggle_multi))
        self.multi_item = self.options.getLastView()
        if not self.is_video:
            self.options.addGap()
            self.options.add(0, "Портрет  ›", R(lambda: self._from_root(self._portrait_page())))
        if self.is_video:
            self.options.addGap()
            self.options.add(0, "Audio FX  ›", R(lambda: self._from_root(self._audio_levels())))
        for item in filters.MAIN_MENU:
            if isinstance(item, filters.FilterCategory):
                inside = any(entry.id == self.active_profile for entry in item.profiles)
                if item is filters.FIRST_CATEGORY:
                    self.options.addGap()
                self.options.add(0, self._title(item.title, inside),
                                 R(lambda key=item.id: self._from_root(self.pages[key])))
            else:
                if is_video and item.id in filters.PHOTO_ONLY:
                    continue
                if item.id == filters.UPSCALE.id:
                    self.options.addGap()
                self.options.add(0, self._title(item.title, item.id == self.active_profile),
                                 R(lambda key=item.id: self._from_root(self._levels(key, None))))
        for item in filters.MAIN_MENU:
            if isinstance(item, filters.FilterCategory):
                self.pages[item.id] = self._category(item)
        self.levels = None

    def show(self):
        self.options.show()

    @staticmethod
    def _title(title, selected):
        return ("✓ %s  ›" if selected else "%s  ›") % title

    def _swipe(self):
        return get_private_field(self.options, "lastLayout").getSwipeBack()

    def _toggle_multi(self):
        # Root popup has dismissWithButtons(False): keep it open so the user can
        # immediately enter a profile and select multiple effects.
        self.multi = not self.multi
        if self.multi_item is not None:
            self.multi_item.setChecked(self.multi)
        if self.on_toggle_multi is not None:
            self.on_toggle_multi(self.multi)

    def _category(self, category):
        page = self.options.makeScrollableSwipeback(AndroidUtilities.dp(LIST_HEIGHT_DP))
        page.setDismissWithButtons(False)
        page.add(_icon("ic_ab_back"), category.title, R(lambda: self._swipe().closeForeground()))
        page.addGap()
        for entry in category.profiles:
            page.add(0, self._title(entry.title, entry.id == self.active_profile),
                     R(lambda key=entry.id, parent=category.id:
                       self._switch(self._levels(key, parent))))
        return page

    def _levels(self, profile_id, category_id):
        self.current_profile = profile_id
        self.current_category = category_id
        if self.levels is None:
            self.levels = self.options.makeSwipeback()
            self.levels.setDismissWithButtons(False)
        else:
            self.levels.getLinearLayout().removeAllViews()
        profile = filters.PROFILES[profile_id]
        back = (lambda: self._switch(self.pages[category_id])) if category_id else (
            lambda: self._swipe().closeForeground())
        self.levels.add(_icon("ic_ab_back"), profile.title, R(back))
        self.levels.addGap()
        for intensity in filters.INTENSITIES:
            effect_id = filters.effect_id(profile_id, intensity.key)
            selected, repeat = self._step(effect_id)
            title = intensity.title + ("  ×%d" % repeat if selected else "")
            callback = (lambda key=effect_id: self._toggle_step(key)) if self.multi else (
                lambda key=effect_id: self._pick(key))
            self.levels.addChecked(selected, title, R(callback))
            if self.multi and selected:
                self.levels.add(0, "−", R(lambda key=effect_id: self._bump(key, -1)))
                self.levels.add(0, "+", R(lambda key=effect_id: self._bump(key, 1)))
        if self.multi:
            self.levels.addGap()
            limit = "/%d" % self.max_chain_steps if self.is_video else ""
            self.levels.add(0, "Применить цепочку (%d%s)" % (len(self.chain), limit), R(self._apply_chain))
        return self.levels

    def _step(self, effect_id):
        for key, repeat in self.chain:
            if key == effect_id:
                return True, repeat
        return False, 0

    def _toggle_step(self, effect_id):
        selected, _ = self._step(effect_id)
        if selected:
            self.chain = [step for step in self.chain if step[0] != effect_id]
        elif len(self.chain) < self.max_chain_steps:
            self.chain.append([effect_id, 1])
        self._refresh_levels()

    def _bump(self, effect_id, delta):
        updated = []
        for key, repeat in self.chain:
            if key == effect_id:
                repeat = max(1, min(MAX_REPEAT, repeat + delta))
            updated.append([key, repeat])
        self.chain = updated
        self._refresh_levels()

    def _refresh_levels(self):
        if self.levels is None or not hasattr(self, "current_profile"):
            return
        self._levels(self.current_profile, self.current_category)

    def _clear_chain(self):
        self.chain = []
        self._refresh_levels()

    def _apply_chain(self):
        if not self.chain:
            return
        self.options.dismiss()
        if self.on_pick_chain is not None:
            self.on_pick_chain(tuple((key, repeat) for key, repeat in self.chain))
        else:
            self.on_pick(self.chain[-1][0])

    def _portrait_page(self):
        if self.portrait_page is None:
            self.portrait_page = self.options.makeScrollableSwipeback(AndroidUtilities.dp(220))
            self.portrait_page.setDismissWithButtons(False)
        else:
            self.portrait_page.getLinearLayout().removeAllViews()
        page = self.portrait_page
        page.add(_icon("ic_ab_back"), "Портрет", R(lambda: self._swipe().closeForeground()))
        page.addGap()
        page.addChecked(self.portrait_mode == "lite", "Portrait Lite  ·  BOKEH %.2f" % self.portrait_strength,
                        R(lambda: self._open_portrait_slider("lite")))
        page.addChecked(self.portrait_mode == "ai", "AI Portrait  ·  BOKEH %.2f" % self.portrait_strength,
                        R(lambda: self._open_portrait_slider("ai")))
        return page

    def _open_portrait_slider(self, mode):
        self.portrait_mode = "ai" if mode == "ai" else "lite"
        self.portrait_value[0] = self.portrait_strength
        if self.portrait_slider_page is None:
            self.portrait_slider_page = self.options.makeSwipeback()
            self.portrait_slider_page.setDismissWithButtons(False)
        else:
            self.portrait_slider_page.getLinearLayout().removeAllViews()
        page = self.portrait_slider_page
        title = "AI Portrait" if self.portrait_mode == "ai" else "Portrait Lite"
        page.add(_icon("ic_ab_back"), title, R(self._portrait_back))
        page.addGap()
        LinearLayout = jclass("android.widget.LinearLayout")
        TextView = jclass("android.widget.TextView")
        SeekBar = jclass("android.widget.SeekBar")
        LayoutParams = jclass("android.widget.LinearLayout$LayoutParams")
        context = self.container.getContext()
        panel = LinearLayout(context)
        panel.setOrientation(LinearLayout.VERTICAL)
        padding = AndroidUtilities.dp(14)
        panel.setPadding(padding, padding, padding, padding)
        label = TextView(context)
        label.setText("BOKEH %.2f" % self.portrait_value[0])
        label.setTextSize(14.0)
        panel.addView(label, LayoutParams(-1, -2))
        seek = SeekBar(context)
        seek.setMax(100)
        seek.setProgress(int(round(self.portrait_value[0] * 100)))
        panel.addView(seek, LayoutParams(-1, -2))
        seek.setOnSeekBarChangeListener(_PortraitSeekListener(
            label, self.portrait_value, self._portrait_preview_changed, self.portrait_mode))
        page.addView(panel)
        page.addGap()
        page.add(0, "Применить", R(self._apply_portrait))
        page.add(0, "Назад", R(self._portrait_back))
        if self.on_portrait_preview is not None:
            self.on_portrait_preview(self.portrait_value[0], self.portrait_mode)
        self._switch(page)

    def _portrait_preview_changed(self, value, mode):
        self.portrait_strength = value
        self.portrait_mode = mode
        if self.on_portrait_preview is not None:
            self.on_portrait_preview(value, mode)

    def _apply_portrait(self):
        self.portrait_strength = self.portrait_value[0]
        self.options.dismiss()
        if self.on_portrait_apply is not None:
            self.on_portrait_apply(self.portrait_strength, self.portrait_mode)

    def _portrait_back(self):
        self.portrait_strength = self.portrait_value[0]
        if self.on_portrait_cancel is not None:
            self.on_portrait_cancel()
        self._switch(self._portrait_page())

    def _audio_levels(self):
        if self.audio_page is None:
            self.audio_page = self.options.makeScrollableSwipeback(AndroidUtilities.dp(LIST_HEIGHT_DP))
            self.audio_page.setDismissWithButtons(False)
        else:
            self.audio_page.getLinearLayout().removeAllViews()
        page = self.audio_page
        page.add(_icon("ic_ab_back"), "Audio FX", R(lambda: self._swipe().closeForeground()))
        page.addGap()
        labels = {
            "telephone": "Телефонная полоса", "radio": "Радио / рация",
            "bad_mic": "Плохой микрофон", "muffled": "За стеной",
            "underwater": "Под водой", "megaphone": "Мегафон",
            "bitcrush": "8-bit / Bitcrush", "lofi": "Lo-Fi / низкий битрейт",
            "overdrive": "Перегрузка", "static": "Треск и помехи",
            "robot": "Робот", "echo": "Эхо", "small_room": "Маленькая комната",
            "cave": "Пещера / реверберация", "vinyl": "Винил",
            "voice_feminine": "Голос: женский", "voice_masculine": "Голос: мужской",
            "voice_child": "Голос: детский", "voice_deep": "Голос: глубокий",
        }
        for effect_id in audio_fx.PRESETS:
            selected, repeat = self._audio_step(effect_id)
            title = labels.get(effect_id, audio_fx.PRESETS[effect_id])
            if selected:
                title += "  ×%d" % repeat
            page.addChecked(selected, title, R(lambda key=effect_id: self._toggle_audio_step(key)))
            if selected:
                page.add(0, "−", R(lambda key=effect_id: self._bump_audio(key, -1)))
                page.add(0, "+", R(lambda key=effect_id: self._bump_audio(key, 1)))
        page.addGap()
        page.add(0, "Применить Audio FX (%d/%d)" % (len(self.audio_chain), audio_fx.MAX_AUDIO_CHAIN_STEPS), R(self._apply_audio_chain))
        page.add(0, "Сбросить Audio FX", R(self._clear_audio_chain))
        return page

    def _audio_step(self, effect_id):
        for key, repeat in self.audio_chain:
            if key == effect_id:
                return True, repeat
        return False, 0

    def _notify_audio_chain(self):
        if self.on_pick_audio_chain is not None:
            self.on_pick_audio_chain(tuple((key, repeat) for key, repeat in self.audio_chain))

    def _toggle_audio_step(self, effect_id):
        selected, _ = self._audio_step(effect_id)
        if selected:
            self.audio_chain = [step for step in self.audio_chain if step[0] != effect_id]
        elif len(self.audio_chain) < audio_fx.MAX_AUDIO_CHAIN_STEPS:
            self.audio_chain.append([effect_id, 1])
        self._notify_audio_chain()
        self._audio_levels()

    def _bump_audio(self, effect_id, delta):
        self.audio_chain = [[key, max(1, min(MAX_REPEAT, repeat + delta)) if key == effect_id else repeat]
                            for key, repeat in self.audio_chain]
        self._notify_audio_chain()
        self._audio_levels()

    def _clear_audio_chain(self):
        self.audio_chain = []
        self._notify_audio_chain()
        self._audio_levels()

    def _apply_audio_chain(self):
        self.options.dismiss()
        if self.on_pick_audio_chain is not None:
            self.on_pick_audio_chain(tuple((key, repeat) for key, repeat in self.audio_chain))
    def _from_root(self, page):
        self.options.openSwipeback(page)

    def _switch(self, page):
        swipe = self._swipe()
        swipe.closeForeground(False)
        swipe.openForeground(get_private_field(page, "foregroundIndex"))

    def _pick(self, effect_id):
        self.options.dismiss()
        self.on_pick(effect_id)
