"""ČEZAR FX menu with single-pick and ordered multi-effect selection."""

from java import jclass

from android_utils import R
from hook_utils import get_private_field

import filters

ItemOptions = jclass("org.telegram.ui.Components.ItemOptions")
Dark = jclass("org.telegram.ui.Stories.DarkThemeResourceProvider")
AndroidUtilities = jclass("org.telegram.messenger.AndroidUtilities")
Gravity = jclass("android.view.Gravity")

LIST_HEIGHT_DP = 360
MAX_REPEAT = 12


def _icon(name):
    try:
        return getattr(jclass("org.telegram.messenger.R$drawable"), name)
    except Exception:
        return 0


class FxMenu:

    def __init__(self, container, anchor, active_effect, on_pick, is_video=False,
                 active_chain=None, on_pick_chain=None):
        self.on_pick = on_pick
        self.on_pick_chain = on_pick_chain
        self.active = active_effect
        self.active_profile, _, self.active_level = (active_effect or "").partition(":")
        self.is_video = bool(is_video)
        self.multi = False
        self.chain = []
        for effect_id, repeat in (active_chain or ()):
            if effect_id not in [step[0] for step in self.chain]:
                self.chain.append([effect_id, max(1, min(MAX_REPEAT, int(repeat)))])
        self.options = ItemOptions.makeOptions(container, Dark(), anchor, True)
        self.options.setGravity(Gravity.RIGHT)
        self.pages = {}
        self.options.addChecked(active_effect is None and not self.chain, "ORIGINAL",
                                R(lambda: self._pick(None)))
        self.options.addGap()
        self.options.add(0, "Выбрать несколько эффектов",
                         R(self._toggle_multi))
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
        self.multi = not self.multi
        if self.multi:
            self._show_chain_page()
        else:
            self._show_chain_page()

    def _show_chain_page(self):
        page = self.options.makeSwipeback() if self.levels is None else self.levels
        self.levels = page
        page.getLinearLayout().removeAllViews()
        page.add(_icon("ic_ab_back"), "Цепочка эффектов", R(lambda: self._swipe().closeForeground()))
        page.addGap()
        page.add(0, "Режим: " + ("МНОЖЕСТВЕННЫЙ ВЫБОР" if self.multi else "ОДИН ЭФФЕКТ"),
                 R(self._toggle_multi))
        page.add(0, "Применить цепочку (%d)" % len(self.chain), R(self._apply_chain))
        page.add(0, "Очистить цепочку", R(self._clear_chain))

    def _category(self, category):
        page = self.options.makeScrollableSwipeback(AndroidUtilities.dp(LIST_HEIGHT_DP))
        page.add(_icon("ic_ab_back"), category.title, R(lambda: self._swipe().closeForeground()))
        page.addGap()
        for entry in category.profiles:
            page.add(0, self._title(entry.title, entry.id == self.active_profile),
                     R(lambda key=entry.id, parent=category.id:
                       self._switch(self._levels(key, parent))))
        return page

    def _levels(self, profile_id, category_id):
        if self.levels is None:
            self.levels = self.options.makeSwipeback()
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
                self.levels.add(0, "Количество: %d" % repeat, R(lambda: None))
                self.levels.add(0, "+", R(lambda key=effect_id: self._bump(key, 1)))
        if self.multi:
            self.levels.addGap()
            self.levels.add(0, "Применить цепочку (%d)" % len(self.chain), R(self._apply_chain))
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
        else:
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
        if self.levels is None:
            return
        # Rebuild the currently visible profile page without changing navigation.
        self.levels.getLinearLayout().removeAllViews()
        page = self.levels
        page.add(_icon("ic_ab_back"), "Цепочка эффектов", R(lambda: self._swipe().closeForeground()))
        page.addGap()
        for effect_id, repeat in self.chain:
            page.add(0, "%s ×%d" % (effect_id, repeat),
                     R(lambda key=effect_id: self._toggle_step(key)))
            page.add(0, "−", R(lambda key=effect_id: self._bump(key, -1)))
            page.add(0, "+", R(lambda key=effect_id: self._bump(key, 1)))
        page.add(0, "Применить цепочку (%d)" % len(self.chain), R(self._apply_chain))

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

    def _from_root(self, page):
        self.options.openSwipeback(page)

    def _switch(self, page):
        swipe = self._swipe()
        swipe.closeForeground(False)
        swipe.openForeground(get_private_field(page, "foregroundIndex"))

    def _pick(self, effect_id):
        self.options.dismiss()
        self.on_pick(effect_id)
