"""Filter catalogue: categories, profiles and their three intensities.

To add a filter, add one profile() call to a category. Nothing else changes:
the menu, the preview and the engine read this file.

Every level is its own set of parameters (merged over NEUTRAL and the
profile's common block), so levels differ in character, not only in amount.
The camera and film names are our own looks inspired by them. They are not
official presets and not copies of any manufacturer's processing.
"""

from collections import namedtuple

FilterIntensity = namedtuple("FilterIntensity", "key title")
FilterProfile = namedtuple("FilterProfile", "id title description engine levels")
FilterCategory = namedtuple("FilterCategory", "id title description note profiles")

INTENSITIES = (
    FilterIntensity("soft", "I · SOFT"),
    FilterIntensity("classic", "II · CLASSIC"),
    FilterIntensity("extreme", "III · EXTREME"),
)

NEUTRAL = dict(
    exposure=0.0, contrast=0.0, shadows=0.0, highlights=0.0,
    black=0.0, white=1.0, gamma=1.0, clarity=0.0,
    saturation=1.0, temperature=0.0, tint=0.0, skin=0.0, hue=(1.0, 1.0, 1.0),
    mix_r=(1.0, 0.0, 0.0), mix_g=(0.0, 1.0, 0.0), mix_b=(0.0, 0.0, 1.0),
    mono=0.0, mono_weights=(0.299, 0.587, 0.114),
    shadow_tint=(0.0, 0.0, 0.0), mid_tint=(0.0, 0.0, 0.0), high_tint=(0.0, 0.0, 0.0),
    grain=0.0, grain_size=1.4, grain_chroma=0.0,
    vignette=0.0, bloom=0.0, halation=0.0, haze=0.0,
    bloom_color=(1.0, 1.0, 1.0), halo_color=(1.0, 0.16, 0.06),
    threshold=0.70, radius=0.020,
    sharpen=0.0, split=0.0, flash=0.0, leak=0.0, glitch=0.0, foliage=0.0,
    sensor=0, jpeg=0,
)


def profile(pid, title, description, common=None, soft=None, classic=None, extreme=None):
    levels = {}
    for key, own in (("soft", soft), ("classic", classic), ("extreme", extreme)):
        params = dict(NEUTRAL)
        params.update(common or {})
        params.update(own or {})
        unknown = set(params) - set(NEUTRAL)
        if unknown:
            raise ValueError("%s: unknown parameters %s" % (pid, sorted(unknown)))
        levels[key] = params
    return FilterProfile(pid, title, description, "grade", levels)


# The two original effects keep their own pipelines (see effects.py).
Y2K = FilterProfile("y2k", "2000s", "Зашакаленное фото из нулевых", "y2k", {
    # sensor: long side before upscaling; jpeg: three save passes
    "soft": dict(sensor=960, jpeg=(62, 52, 80), rescale=None, grade=0.45, noise=0.25,
                 sharp=0.35, pixels=False),
    "classic": dict(sensor=640, jpeg=(38, 30, 55), rescale=0.90, grade=0.75, noise=0.55,
                    sharp=0.65, pixels=True),
    "extreme": dict(sensor=420, jpeg=(20, 14, 30), rescale=0.83, grade=1.00, noise=1.00,
                    sharp=1.00, pixels=True),
})
VIBE = FilterProfile("vibe", "2021 VIBE", "Фиолетовая подсветка и свечение", "vibe", {
    "soft": dict(strength=0.32), "classic": dict(strength=0.60), "extreme": dict(strength=1.00),
})


CAMERA = (
    profile("leica_classic", "LEICA CLASSIC", "Тепло, плотный контраст, живая кожа",
            common=dict(skin=0.5),
            soft=dict(contrast=0.14, temperature=0.12, saturation=1.02, vignette=0.10,
                      highlights=-0.06),
            classic=dict(contrast=0.30, temperature=0.22, saturation=1.04, vignette=0.22,
                         highlights=-0.14, black=0.012, hue=(1.06, 0.84, 0.88),
                         shadow_tint=(-0.008, 0.002, 0.016), high_tint=(0.030, 0.014, -0.018),
                         clarity=0.12, grain=0.015),
            extreme=dict(contrast=0.52, temperature=0.30, saturation=1.06, vignette=0.40,
                         highlights=-0.22, gamma=1.08, hue=(1.10, 0.68, 0.74),
                         shadow_tint=(-0.030, 0.006, 0.040), high_tint=(0.062, 0.030, -0.040),
                         clarity=0.24, grain=0.035)),
    profile("hasselblad", "HASSELBLAD NATURAL", "Натуральные цвета, мягкие переходы",
            common=dict(skin=0.7),
            soft=dict(shadows=0.05, highlights=-0.07, saturation=0.98),
            classic=dict(shadows=0.14, highlights=-0.20, saturation=0.95, contrast=0.08,
                         temperature=0.03, hue=(1.02, 0.94, 0.97), clarity=0.08,
                         high_tint=(0.008, 0.004, -0.002)),
            extreme=dict(shadows=0.24, highlights=-0.34, saturation=0.92, contrast=0.22,
                         temperature=0.06, hue=(1.08, 0.88, 1.08), clarity=0.18,
                         shadow_tint=(-0.012, 0.002, 0.018), high_tint=(0.022, 0.012, -0.008))),
    profile("classic_chrome", "FUJIFILM CLASSIC CHROME", "Приглушённо, спокойно, документально",
            soft=dict(saturation=0.86, temperature=-0.05, contrast=0.08, hue=(0.96, 0.92, 0.90)),
            classic=dict(saturation=0.70, temperature=-0.10, contrast=0.24, shadows=-0.04,
                         highlights=-0.10, hue=(0.90, 0.76, 0.82), black=0.015,
                         shadow_tint=(-0.016, 0.006, 0.018), high_tint=(0.006, 0.004, -0.010),
                         mix_b=(0.0, 0.07, 0.93)),
            extreme=dict(saturation=0.54, temperature=-0.16, contrast=0.40, shadows=-0.08,
                         highlights=-0.18, hue=(0.82, 0.58, 0.72), black=0.030, white=0.97,
                         shadow_tint=(-0.034, 0.012, 0.034), high_tint=(0.016, 0.010, -0.022),
                         mix_b=(0.0, 0.15, 0.85), grain=0.028)),
    profile("nostalgic_neg", "FUJIFILM NOSTALGIC NEG", "Золотые света, тёплая пастель",
            common=dict(skin=0.3),
            soft=dict(temperature=0.14, saturation=0.96, black=0.022,
                      high_tint=(0.032, 0.018, -0.022)),
            classic=dict(temperature=0.24, saturation=0.90, black=0.045, white=0.975,
                         contrast=0.06, shadows=0.10, hue=(1.08, 0.82, 0.84),
                         shadow_tint=(0.006, 0.004, 0.012), high_tint=(0.085, 0.048, -0.050)),
            extreme=dict(temperature=0.36, saturation=0.84, black=0.080, white=0.955,
                         shadows=0.18, contrast=0.04, hue=(1.14, 0.72, 0.72), haze=0.10,
                         shadow_tint=(0.028, 0.004, 0.018), high_tint=(0.140, 0.082, -0.080),
                         grain=0.025)),
    profile("monochrom", "LEICA MONOCHROM", "Ч/б: глубокие тени и фактура",
            common=dict(mono=1.0, mono_weights=(0.36, 0.53, 0.11)),
            soft=dict(contrast=0.20, clarity=0.18, sharpen=0.20),
            classic=dict(contrast=0.46, clarity=0.40, sharpen=0.40, gamma=1.10,
                         vignette=0.20, grain=0.025),
            extreme=dict(contrast=0.78, clarity=0.70, sharpen=0.65, gamma=1.24,
                         vignette=0.42, grain=0.055, mono_weights=(0.55, 0.40, 0.05))),
    profile("leica_blue", "LEICA BLUE", "Холодный синий и циан",
            soft=dict(temperature=-0.20, saturation=0.94, shadow_tint=(-0.012, 0.004, 0.030)),
            classic=dict(temperature=-0.42, saturation=0.86, contrast=0.18,
                         hue=(0.84, 0.82, 1.14), shadow_tint=(-0.035, 0.012, 0.075),
                         mid_tint=(-0.030, 0.012, 0.040), high_tint=(-0.025, 0.012, 0.020)),
            extreme=dict(temperature=-0.66, saturation=0.74, contrast=0.32, gamma=1.08,
                         hue=(0.66, 0.70, 1.28), shadow_tint=(-0.060, 0.030, 0.140),
                         mid_tint=(-0.075, 0.035, 0.095), high_tint=(-0.070, 0.030, 0.040),
                         vignette=0.28)),
    profile("leica_teal", "LEICA TEAL", "Сине-зелёные тени, яркие света",
            common=dict(skin=0.35),
            soft=dict(contrast=0.14, shadow_tint=(-0.022, 0.018, 0.022),
                      high_tint=(0.018, 0.008, -0.012)),
            classic=dict(contrast=0.34, saturation=0.92, shadow_tint=(-0.060, 0.045, 0.058),
                         mid_tint=(-0.028, 0.022, 0.022), high_tint=(0.050, 0.022, -0.036),
                         hue=(1.02, 0.72, 0.92), mix_g=(0.0, 0.92, 0.08), vignette=0.18),
            extreme=dict(contrast=0.54, saturation=0.90, gamma=1.08,
                         shadow_tint=(-0.110, 0.085, 0.108), mid_tint=(-0.065, 0.050, 0.052),
                         high_tint=(0.100, 0.044, -0.072), hue=(1.08, 0.50, 0.90),
                         mix_g=(0.0, 0.84, 0.16), vignette=0.34, clarity=0.15)),
    profile("zeiss_t", "ZEISS T*", "Чистые плотные цвета и микроконтраст",
            common=dict(skin=0.5),
            soft=dict(contrast=0.12, saturation=1.08, clarity=0.14, sharpen=0.15),
            classic=dict(contrast=0.26, saturation=1.15, clarity=0.32, sharpen=0.30,
                         hue=(1.02, 0.98, 1.12), highlights=-0.10,
                         shadow_tint=(-0.010, -0.002, 0.020), vignette=0.14),
            extreme=dict(contrast=0.46, saturation=1.26, clarity=0.60, sharpen=0.50,
                         hue=(1.06, 0.96, 1.24), highlights=-0.18, gamma=1.06,
                         shadow_tint=(-0.024, -0.004, 0.046), vignette=0.28)),
    profile("zeiss_planar", "ZEISS PLANAR", "Портрет: мягкие света, живая кожа",
            common=dict(skin=0.65, bloom_color=(1.0, 0.94, 0.88), threshold=0.60),
            soft=dict(temperature=0.06, highlights=-0.10, bloom=0.14, vignette=0.14,
                      clarity=0.06),
            classic=dict(temperature=0.12, highlights=-0.18, shadows=0.08, bloom=0.30,
                         vignette=0.30, contrast=0.08, saturation=1.02, clarity=0.10,
                         high_tint=(0.022, 0.010, -0.010)),
            extreme=dict(temperature=0.18, highlights=-0.24, shadows=0.14, bloom=0.55,
                         vignette=0.50, contrast=0.12, saturation=1.04, haze=0.12,
                         radius=0.030, high_tint=(0.045, 0.020, -0.022),
                         shadow_tint=(0.008, -0.004, 0.012))),
    profile("zeiss_distagon", "ZEISS DISTAGON", "Пейзаж: резкость и глубокая синева",
            soft=dict(sharpen=0.30, clarity=0.12, temperature=-0.07, hue=(1.0, 1.04, 1.12),
                      contrast=0.10),
            classic=dict(sharpen=0.55, clarity=0.28, temperature=-0.13, contrast=0.24,
                         hue=(0.98, 1.08, 1.28), highlights=-0.18, saturation=1.06,
                         mid_tint=(-0.010, 0.002, 0.018)),
            extreme=dict(sharpen=0.85, clarity=0.55, temperature=-0.20, contrast=0.40,
                         hue=(0.96, 1.12, 1.48), highlights=-0.30, saturation=1.12,
                         mid_tint=(-0.024, 0.004, 0.040), vignette=0.30, exposure=-0.10)),
    profile("zeiss_biotar", "ZEISS BIOTAR", "Старая оптика: свечение и виньетка",
            common=dict(threshold=0.55, radius=0.032, grain_size=1.6),
            soft=dict(vignette=0.30, haze=0.08, contrast=-0.04, temperature=0.08,
                      saturation=0.96),
            classic=dict(vignette=0.52, haze=0.18, contrast=-0.06, temperature=0.15,
                         saturation=0.90, bloom=0.24, black=0.030, grain=0.022,
                         shadow_tint=(-0.004, 0.012, 0.004), high_tint=(0.028, 0.018, -0.018)),
            extreme=dict(vignette=0.78, haze=0.32, contrast=-0.08, temperature=0.22,
                         saturation=0.82, bloom=0.50, black=0.062, grain=0.045,
                         split=0.0022, shadow_tint=(-0.008, 0.026, 0.008),
                         high_tint=(0.060, 0.038, -0.040))),
)

FILM = (
    profile("portra400", "KODAK PORTRA 400", "Нежная кожа, тепло, мягкое зерно",
            common=dict(skin=0.35, grain_size=1.5),
            soft=dict(temperature=0.08, saturation=0.96, shadows=0.08, highlights=-0.08,
                      grain=0.022),
            classic=dict(temperature=0.16, saturation=0.92, contrast=-0.06, shadows=0.16,
                         highlights=-0.18, black=0.028, hue=(1.04, 0.84, 0.90),
                         shadow_tint=(-0.006, 0.008, 0.012), high_tint=(0.040, 0.022, -0.012),
                         grain=0.045),
            extreme=dict(temperature=0.26, saturation=0.88, contrast=-0.12, shadows=0.26,
                         highlights=-0.26, black=0.055, white=0.97, exposure=0.12,
                         hue=(1.08, 0.70, 0.82), shadow_tint=(-0.018, 0.018, 0.022),
                         high_tint=(0.078, 0.042, -0.024), grain=0.080, grain_chroma=0.35)),
    profile("gold200", "KODAK GOLD 200", "Золото в светах, сочное тепло",
            common=dict(grain_size=1.6),
            soft=dict(temperature=0.18, saturation=1.08, high_tint=(0.034, 0.018, -0.028),
                      grain=0.020),
            classic=dict(temperature=0.32, saturation=1.18, contrast=0.18, black=0.020,
                         hue=(1.12, 0.94, 0.80), high_tint=(0.075, 0.042, -0.070),
                         shadow_tint=(0.016, 0.004, -0.008), vignette=0.14, grain=0.045),
            extreme=dict(temperature=0.46, saturation=1.28, contrast=0.28, black=0.050,
                         white=0.965, hue=(1.20, 0.90, 0.64), high_tint=(0.130, 0.075, -0.120),
                         shadow_tint=(0.042, 0.012, -0.012), vignette=0.30, grain=0.085,
                         grain_chroma=0.45)),
    profile("cinestill800t", "CINESTILL 800T", "Ночь, неон и красные ореолы",
            common=dict(halo_color=(1.0, 0.12, 0.04), grain_size=1.5),
            soft=dict(temperature=-0.16, halation=0.50, threshold=0.78, radius=0.014,
                      grain=0.025, shadow_tint=(-0.006, 0.006, 0.018)),
            classic=dict(temperature=-0.32, halation=1.05, threshold=0.68, radius=0.022,
                         contrast=0.16, bloom=0.18, bloom_color=(1.0, 0.55, 0.50),
                         shadow_tint=(-0.025, 0.020, 0.048), grain=0.055),
            extreme=dict(temperature=-0.50, halation=1.80, threshold=0.55, radius=0.036,
                         contrast=0.30, bloom=0.45, bloom_color=(1.0, 0.34, 0.42),
                         gamma=1.14, saturation=1.14, shadow_tint=(-0.045, 0.034, 0.095),
                         vignette=0.30, grain=0.085, grain_chroma=0.4)),
    profile("acros", "FUJIFILM ACROS", "Ч/б плёнка: детали и зерно",
            common=dict(mono=1.0, mono_weights=(0.28, 0.58, 0.14), grain_size=1.3),
            soft=dict(contrast=0.10, shadows=0.06, sharpen=0.25, grain=0.025),
            classic=dict(contrast=0.26, sharpen=0.48, clarity=0.20, highlights=-0.08,
                         black=0.016, grain=0.060),
            extreme=dict(contrast=0.46, sharpen=0.80, clarity=0.38, highlights=-0.12,
                         black=0.030, white=0.975, grain=0.130, grain_size=1.9)),
    profile("agfa_vista", "AGFA VISTA", "Насыщенная тёплая плёнка с красным",
            common=dict(grain_size=1.5),
            soft=dict(saturation=1.14, temperature=0.08, contrast=0.08, grain=0.018),
            classic=dict(saturation=1.28, temperature=0.14, tint=0.14, contrast=0.22,
                         hue=(1.12, 1.02, 1.08), shadow_tint=(0.004, 0.008, 0.022),
                         high_tint=(0.034, 0.006, -0.026), grain=0.042),
            extreme=dict(saturation=1.45, temperature=0.20, tint=0.28, contrast=0.38,
                         hue=(1.22, 1.08, 1.14), shadow_tint=(0.010, 0.020, 0.048),
                         high_tint=(0.068, 0.008, -0.045), vignette=0.24, grain=0.075,
                         grain_chroma=0.4)),
    profile("polaroid", "POLAROID", "Выцветший моментальный снимок",
            common=dict(grain_size=1.8),
            soft=dict(black=0.055, white=0.97, contrast=-0.08, saturation=0.92,
                      high_tint=(0.018, 0.012, -0.012), grain=0.015),
            classic=dict(black=0.110, white=0.945, contrast=-0.14, saturation=0.82,
                         temperature=0.08, shadow_tint=(-0.014, 0.024, 0.032),
                         high_tint=(0.040, 0.026, -0.030), vignette=0.18, haze=0.06,
                         grain=0.030),
            extreme=dict(black=0.180, white=0.905, contrast=-0.20, saturation=0.66,
                         temperature=0.14, shadow_tint=(-0.022, 0.044, 0.056),
                         high_tint=(0.072, 0.046, -0.058), vignette=0.38, haze=0.18,
                         grain=0.050)),
)

DIGITAL = (
    profile("digicam2010", "DIGICAM 2010", "Вспышка в лоб и цифровая резкость",
            soft=dict(flash=0.35, sharpen=0.40, temperature=-0.08, contrast=0.10),
            classic=dict(flash=0.70, sharpen=0.85, temperature=-0.16, contrast=0.28,
                         saturation=1.06, sensor=1600, jpeg=80, grain=0.018, grain_size=1.2),
            extreme=dict(flash=1.15, sharpen=1.35, temperature=-0.26, contrast=0.44,
                         saturation=1.08, exposure=0.10, gamma=1.08, sensor=1100, jpeg=58,
                         grain=0.035, grain_size=1.2)),
    profile("cybershot", "CYBERSHOT", "Старая мыльница: шум, цвет, JPEG",
            common=dict(grain_chroma=0.8, grain_size=1.7),
            soft=dict(saturation=1.14, flash=0.20, grain=0.030, sensor=1600, jpeg=72,
                      sharpen=0.30),
            classic=dict(saturation=1.28, flash=0.45, contrast=0.20, grain=0.065,
                         sensor=1100, jpeg=48, sharpen=0.65, highlights=0.10,
                         temperature=0.04, tint=0.08),
            extreme=dict(saturation=1.45, flash=0.75, contrast=0.34, grain=0.120,
                         sensor=720, jpeg=26, sharpen=1.00, highlights=0.18,
                         temperature=0.06, tint=0.16, exposure=0.08)),
    profile("tumblr2014", "TUMBLR 2014", "Приглушённо, холодные тени, дымка",
            soft=dict(saturation=0.84, black=0.040, shadow_tint=(-0.010, 0.004, 0.026),
                      haze=0.05),
            classic=dict(saturation=0.66, black=0.090, white=0.97, contrast=0.06,
                         shadow_tint=(-0.016, 0.010, 0.055), high_tint=(0.020, 0.006, 0.004),
                         haze=0.14, vignette=0.18, grain=0.022),
            extreme=dict(saturation=0.46, black=0.150, white=0.94, contrast=0.12,
                         temperature=-0.08, shadow_tint=(-0.020, 0.016, 0.098),
                         high_tint=(0.040, 0.006, 0.012), haze=0.28, vignette=0.34,
                         grain=0.048)),
    profile("vsco2016", "VSCO 2016", "Выцветшие цвета и плёночное зерно",
            common=dict(skin=0.3, grain_size=1.6),
            soft=dict(black=0.045, contrast=-0.08, saturation=0.90, grain=0.025),
            classic=dict(black=0.095, white=0.97, contrast=-0.10, saturation=0.78,
                         temperature=0.05, hue=(1.02, 0.72, 0.84), shadows=0.08,
                         shadow_tint=(0.002, 0.012, 0.014), grain=0.055),
            extreme=dict(black=0.160, white=0.945, contrast=-0.12, saturation=0.62,
                         temperature=0.12, hue=(1.04, 0.45, 0.66), shadows=0.12,
                         shadow_tint=(0.006, 0.030, 0.032), high_tint=(0.034, 0.016, -0.020),
                         grain=0.100)),
    profile("neon_night", "NEON NIGHT", "Неон, холодные тени, ночные огни",
            common=dict(bloom_color=(1.0, 0.45, 0.95), halo_color=(0.10, 0.75, 1.0)),
            soft=dict(contrast=0.14, saturation=1.14, bloom=0.35, halation=0.25,
                      threshold=0.78, shadow_tint=(-0.012, 0.006, 0.038), exposure=-0.08),
            classic=dict(contrast=0.30, saturation=1.34, bloom=0.75, halation=0.65,
                         threshold=0.72, radius=0.028, exposure=-0.22,
                         shadow_tint=(-0.030, 0.014, 0.085), mid_tint=(0.016, -0.014, 0.044),
                         high_tint=(0.040, -0.022, 0.044), vignette=0.24),
            extreme=dict(contrast=0.46, saturation=1.58, bloom=1.30, halation=1.20,
                         threshold=0.64, radius=0.040, exposure=-0.42, gamma=1.08,
                         shadow_tint=(-0.050, 0.030, 0.160), mid_tint=(0.045, -0.034, 0.088),
                         high_tint=(0.085, -0.045, 0.080), vignette=0.40)),
)

CREATIVE = (
    profile("light_leak", "LIGHT LEAK", "Красно-оранжевые засветы по краям",
            soft=dict(leak=0.45, black=0.015),
            classic=dict(leak=0.85, black=0.040, temperature=0.10, contrast=-0.04, grain=0.028),
            extreme=dict(leak=1.40, black=0.075, temperature=0.20, contrast=-0.08,
                         haze=0.12, grain=0.055)),
    profile("dream_glow", "DREAM GLOW", "Мягкое свечение и лёгкая дымка",
            common=dict(threshold=0.45, radius=0.030),
            soft=dict(bloom=0.35, haze=0.14),
            classic=dict(bloom=0.70, haze=0.32, contrast=-0.08, black=0.030,
                         bloom_color=(1.0, 0.95, 0.94), saturation=0.96),
            extreme=dict(bloom=1.00, haze=0.52, contrast=-0.14, black=0.070,
                         threshold=0.38, radius=0.045, bloom_color=(1.0, 0.88, 0.95),
                         high_tint=(0.022, 0.006, 0.020))),
    profile("infrared", "INFRARED", "Розовые и красные «инфра»-цвета",
            soft=dict(mix_r=(0.74, 0.40, -0.14), mix_g=(0.24, 0.72, 0.04),
                      mix_b=(0.02, 0.18, 0.80), foliage=0.62, high_tint=(0.024, -0.008, 0.012)),
            classic=dict(mix_r=(0.45, 0.80, -0.25), mix_g=(0.58, 0.34, 0.08),
                         mix_b=(0.04, 0.36, 0.60), foliage=0.80, saturation=1.12,
                         contrast=0.14, high_tint=(0.055, -0.020, 0.030),
                         mid_tint=(0.030, -0.012, 0.012)),
            extreme=dict(mix_r=(0.20, 1.20, -0.30), mix_g=(0.86, 0.04, 0.10),
                         mix_b=(0.06, 0.54, 0.40), foliage=1.20, saturation=1.34,
                         contrast=0.28, high_tint=(0.110, -0.045, 0.060),
                         mid_tint=(0.085, -0.040, 0.032))),
    profile("bleach_bypass", "BLEACH BYPASS", "Серебро, жёсткий контраст",
            soft=dict(mono=0.28, contrast=0.24, clarity=0.10),
            classic=dict(mono=0.55, contrast=0.55, clarity=0.30, highlights=0.06,
                         gamma=1.06, grain=0.025),
            extreme=dict(mono=0.76, contrast=0.95, clarity=0.55, highlights=0.14,
                         gamma=1.14, vignette=0.24, grain=0.055,
                         shadow_tint=(-0.008, 0.002, 0.010))),
    profile("rgb_split", "RGB SPLIT", "Разъезжающиеся цветовые каналы",
            soft=dict(split=0.0035),
            classic=dict(split=0.009, saturation=1.10, contrast=0.10, glitch=0.20),
            extreme=dict(split=0.022, saturation=1.20, contrast=0.18, glitch=1.00)),
    profile("blue_hour", "BLUE HOUR", "Сумерки: глубокие синие тени",
            soft=dict(temperature=-0.16, exposure=-0.10, shadow_tint=(-0.012, 0.002, 0.040)),
            classic=dict(temperature=-0.30, exposure=-0.30, contrast=0.14, saturation=0.90,
                         shadow_tint=(-0.025, 0.006, 0.110), mid_tint=(-0.020, 0.000, 0.058),
                         high_tint=(0.018, 0.000, 0.004), vignette=0.18),
            extreme=dict(temperature=-0.45, exposure=-0.58, contrast=0.24, saturation=0.80,
                         shadow_tint=(-0.030, 0.012, 0.200), mid_tint=(-0.050, 0.000, 0.125),
                         high_tint=(0.010, -0.006, 0.030), vignette=0.36, gamma=1.06)),
)

# menu order; "y2k" and "vibe" are single filters shown directly in the main menu
# Not a look but a restoration step: bigger, cleaner, sharper. No AI, no new detail.
# clean: how strongly noise and JPEG blocks are smoothed; sharp: edge sharpening
UPSCALE = FilterProfile("upscale", "UPSCALE", "Увеличение до 2560 px, очистка и резкость", "upscale", {
    "soft": dict(clean=0.30, sharp=0.30),
    "classic": dict(clean=0.55, sharp=0.65),
    "extreme": dict(clean=0.90, sharp=1.00),
})

# The neural network (Real-ESRGAN general x4v3). mix: share of its picture over a
# plain bicubic enlargement; below 1 some of the original texture shows through
NEURAL = FilterProfile("neural", "AI UPSCALE", "Нейросеть на GPU телефона: восстановление и увеличение", "neural", {
    "soft": dict(mix=0.50),
    "classic": dict(mix=0.80),
    "extreme": dict(mix=1.00),
})

# change the picture size, which the video path cannot do
PHOTO_ONLY = frozenset(["upscale", "neural"])

MAIN_MENU = (
    Y2K,
    VIBE,
    FilterCategory("camera", "CAMERA SIGNATURES", "Стили камер",
                   "Авторские профили по мотивам, не официальные пресеты", CAMERA),
    FilterCategory("film", "ANALOG FILM", "Плёнка",
                   "Авторская эмуляция по мотивам, не официальные пресеты", FILM),
    FilterCategory("digital", "DIGITAL ERA", "Цифровые камеры и интернет", "", DIGITAL),
    FilterCategory("creative", "CREATIVE FX", "Художественные эффекты", "", CREATIVE),
    UPSCALE,
    NEURAL,
)


FIRST_CATEGORY = next(item for item in MAIN_MENU if isinstance(item, FilterCategory))


def all_profiles():
    for item in MAIN_MENU:
        if isinstance(item, FilterCategory):
            for entry in item.profiles:
                yield entry
        else:
            yield item


PROFILES = {entry.id: entry for entry in all_profiles()}


def effect_id(profile_id, level):
    return "%s:%s" % (profile_id, level)


def split_id(value):
    profile_id, _, level = value.partition(":")
    if profile_id not in PROFILES or level not in PROFILES[profile_id].levels:
        raise ValueError("unknown effect: %r" % (value,))
    return PROFILES[profile_id], level
