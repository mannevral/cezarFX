"""The ČEZAR FX popup: the app's own animated ItemOptions menu with submenus.

Main menu -> category -> filter -> three levels. The popup's swipe-back layout
holds one submenu at a time, so there is one reusable "levels" page and one page
per category.
"""

from java import jclass

from android_utils import R
from hook_utils import get_private_field

import filters

ItemOptions = jclass("org.telegram.ui.Components.ItemOptions")
Dark = jclass("org.telegram.ui.Stories.DarkThemeResourceProvider")
AndroidUtilities = jclass("org.telegram.messenger.AndroidUtilities")
Gravity = jclass("android.view.Gravity")

LIST_HEIGHT_DP = 360


def _icon(name):
    try:
        return getattr(jclass("org.telegram.messenger.R$drawable"), name)
    except Exception:
        return 0


class FxMenu:

    def __init__(self, container, anchor, active_effect, on_pick, is_video=False):
        """on_pick(effect_id or None for ORIGINAL) is called after the menu closes."""
        self.on_pick = on_pick
        self.active = active_effect
        self.active_profile, _, self.active_level = (active_effect or "").partition(":")
        self.options = ItemOptions.makeOptions(container, Dark(), anchor, True)
        # The popup window is as wide as its widest submenu and the pages sit at
        # its left, so the menu ended up left of the button. This is the app's
        # own switch for menus that hang off their right edge.
        self.options.setGravity(Gravity.RIGHT)
        self.pages = {}

        self.options.addChecked(active_effect is None, "ORIGINAL", R(lambda: self._pick(None)))
        self.options.addGap()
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

    # ---- pages ----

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
        if category_id is None:
            back = lambda: self._swipe().closeForeground()
        else:
            back = lambda: self._switch(self.pages[category_id])
        self.levels.add(_icon("ic_ab_back"), profile.title, R(back))
        self.levels.addGap()
        for intensity in filters.INTENSITIES:
            effect_id = filters.effect_id(profile_id, intensity.key)
            self.levels.addChecked(effect_id == self.active, intensity.title,
                                   R(lambda effect_id=effect_id: self._pick(effect_id)))
        return self.levels

    # ---- navigation ----

    def _from_root(self, page):
        # also tells the popup not to close on this tap
        self.options.openSwipeback(page)

    def _switch(self, page):
        """Submenu to submenu: reset without animation, then slide the new page in.

        Not openSwipeback(): from inside a submenu its "do not close" flag would
        stay set and swallow the next real close.
        """
        swipe = self._swipe()
        swipe.closeForeground(False)
        swipe.openForeground(get_private_field(page, "foregroundIndex"))

    def _pick(self, effect_id):
        self.options.dismiss()
        self.on_pick(effect_id)
