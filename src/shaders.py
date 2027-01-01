"""GLSL ES 1.00 shaders. Texture row 0 is the top of the picture, v grows downwards."""

VERTEX = """
attribute vec2 aPos;
varying vec2 vUv;
void main() {
    vUv = aPos * 0.5 + 0.5;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

_HEAD = """
precision highp float;
varying vec2 vUv;
uniform sampler2D uImage;
uniform vec2 uTexel;
uniform vec2 uSeed; /* zero for photos; moves the noise in video */
float luma(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
float hash(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}
"""

# Old compact camera: blown highlights, harsh contrast, colour cast, sensor noise.
Y2K_CAMERA = _HEAD + """
uniform vec2 uGrade; /* x: colour damage, y: noise; 1.0 = full */

void main() {
    vec3 src = texture2D(uImage, vUv).rgb;
    vec3 c = src;

    /* cheap sensor: colour planes are slightly misaligned */
    c.r = mix(c.r, texture2D(uImage, vUv + vec2(uTexel.x, 0.0)).r, 0.5);
    c.b = mix(c.b, texture2D(uImage, vUv - vec2(uTexel.x, 0.0)).b, 0.5);

    /* highlights bleed into their neighbours */
    float halo = 0.0;
    for (int i = 0; i < 8; i++) {
        float a = float(i) * 0.7853982;
        vec2 o = vec2(cos(a), sin(a)) * uTexel * 3.5;
        halo += smoothstep(0.68, 1.0, luma(texture2D(uImage, vUv + o).rgb));
    }
    halo /= 8.0;

    c *= 1.13;
    c = (c - 0.5) * 1.17 + 0.5;
    c += halo * vec3(0.20, 0.19, 0.15);

    float l = luma(c);
    c = mix(vec3(l), c, 1.22);
    c *= mix(vec3(0.93, 1.03, 1.02), vec3(1.07, 1.02, 0.89), smoothstep(0.15, 0.85, l));
    c = c * 0.95 + 0.035;
    c = mix(src, c, uGrade.x);

    vec2 px = floor(vUv / uTexel) + uSeed;
    float grain = hash(px) - 0.5;
    vec3 chroma = vec3(hash(floor(px / 2.0) + 17.0),
                       hash(floor(px / 2.0) + 41.0),
                       hash(floor(px / 2.0) + 73.0)) - 0.5;
    float amount = mix(1.4, 0.5, clamp(l, 0.0, 1.0));
    c += (grain * 0.065 + chroma * 0.070) * amount * uGrade.y;

    c = floor(clamp(c, 0.0, 1.0) * 48.0 + 0.5) / 48.0;
    gl_FragColor = vec4(c, 1.0);
}
"""

# In-camera over-sharpening: halos around strong edges only.
Y2K_SHARPEN = _HEAD + """
uniform vec2 uSharp; /* x: amount, 1.0 = full */

void main() {
    vec3 c = texture2D(uImage, vUv).rgb;
    vec3 blur = (texture2D(uImage, vUv + vec2(uTexel.x, 0.0)).rgb
               + texture2D(uImage, vUv - vec2(uTexel.x, 0.0)).rgb
               + texture2D(uImage, vUv + vec2(0.0, uTexel.y)).rgb
               + texture2D(uImage, vUv - vec2(0.0, uTexel.y)).rgb) * 0.25;
    vec3 d = c - blur;
    float edge = smoothstep(0.02, 0.10, abs(luma(d)));
    c += d * (0.25 + 1.35 * edge) * uSharp.x;
    gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}
"""

# Night shot under violet light. uGlow is a heavily blurred copy of the picture.
VIBE = _HEAD + """
uniform sampler2D uGlow;
uniform vec2 uStrength; /* x: share of the effect, 1.0 = full */

vec3 ramp(float t) {
    vec3 c = mix(vec3(0.020, 0.004, 0.055), vec3(0.170, 0.045, 0.360), smoothstep(0.00, 0.30, t));
    c = mix(c, vec3(0.520, 0.190, 0.860), smoothstep(0.28, 0.60, t));
    c = mix(c, vec3(0.820, 0.520, 1.000), smoothstep(0.58, 0.85, t));
    c = mix(c, vec3(0.975, 0.880, 1.000), smoothstep(0.84, 1.00, t));
    return c;
}

void main() {
    vec3 src = texture2D(uImage, vUv).rgb;
    vec3 soft = texture2D(uGlow, vUv).rgb;
    float l = luma(src);
    float around = luma(soft);

    /* evening exposure: keeps shadows dark */
    float night = pow(l, 1.18);

    /* how much this point counts as "lit" */
    float lit = smoothstep(0.12, 0.78, mix(l, around, 0.30));

    /* object colours survive underneath a violet light source */
    vec3 under = mix(vec3(l), src, 0.80) * mix(vec3(0.58, 0.46, 0.90), vec3(0.88, 0.55, 1.12), lit);
    under = pow(max(under, 0.0), vec3(1.10));

    vec3 c = mix(under, ramp(night), mix(0.28, 0.76, lit));

    /* two lamps: violet from the left, magenta from the right */
    float side = smoothstep(0.0, 1.0, vUv.x * 0.85 + (1.0 - vUv.y) * 0.15);
    vec3 lamp = mix(vec3(0.46, 0.08, 1.00), vec3(1.00, 0.10, 0.80), side);
    c *= mix(vec3(1.0), 0.72 + lamp * 0.52, lit * 0.45);

    /* glow around bright areas (screen blend) */
    float bloom = smoothstep(0.22, 0.80, around);
    vec3 glow = lamp * bloom * 0.46 + soft * vec3(0.34, 0.08, 0.52) * bloom;
    c = 1.0 - (1.0 - clamp(c, 0.0, 1.0)) * (1.0 - clamp(glow, 0.0, 1.0));

    /* local contrast so that structure stays readable under the glow */
    c += clamp(l - around, -0.04, 0.30) * 0.16;

    /* violet floor in the shadows and a soft vignette */
    c += vec3(0.022, 0.000, 0.055) * (1.0 - smoothstep(0.0, 0.5, l));
    vec2 q = vUv - 0.5;
    c *= 1.0 - smoothstep(0.18, 0.62, dot(q, q)) * 0.42;

    c += (hash(floor(vUv / uTexel)) - 0.5) * 0.018;
    c = mix(src, clamp(c, 0.0, 1.0), uStrength.x);
    gl_FragColor = vec4(c, 1.0);
}
"""

# ---- profile driven grading (see filters.py for the parameters) ----

BLUR = """
precision highp float;
varying vec2 vUv;
uniform sampler2D uImage;
uniform vec2 uStep;
void main() {
    vec3 sum = texture2D(uImage, vUv).rgb * 0.2270;
    sum += (texture2D(uImage, vUv + uStep).rgb + texture2D(uImage, vUv - uStep).rgb) * 0.1946;
    sum += (texture2D(uImage, vUv + uStep * 2.0).rgb + texture2D(uImage, vUv - uStep * 2.0).rgb) * 0.1216;
    sum += (texture2D(uImage, vUv + uStep * 3.0).rgb + texture2D(uImage, vUv - uStep * 3.0).rgb) * 0.0541;
    sum += (texture2D(uImage, vUv + uStep * 4.0).rgb + texture2D(uImage, vUv - uStep * 4.0).rgb) * 0.0162;
    gl_FragColor = vec4(sum, 1.0);
}
"""

HIGHLIGHTS = """
precision highp float;
varying vec2 vUv;
uniform sampler2D uImage;
uniform vec2 uCut;
void main() {
    vec3 c = texture2D(uImage, vUv).rgb;
    float l = dot(c, vec3(0.299, 0.587, 0.114));
    gl_FragColor = vec4(c * smoothstep(uCut.x, min(uCut.x + 0.25, 1.0), l), 1.0);
}
"""

GRADE = _HEAD + """
uniform sampler2D uGlow;
uniform sampler2D uHigh;
uniform vec2 uRef;
uniform vec4 uTone;     /* exposure, contrast, shadows, highlights */
uniform vec4 uLevels;   /* black, white, gamma, clarity */
uniform vec4 uColor;    /* saturation, temperature, tint, skin protection */
uniform vec3 uHue;      /* saturation of warm, green and blue colours */
uniform vec3 uMixR, uMixG, uMixB;
uniform vec4 uMono;     /* weights, amount */
uniform vec3 uShadowTint, uMidTint, uHighTint;
uniform vec3 uGrain;    /* amount, size, colour */
uniform vec4 uOptics;   /* vignette, bloom, halation, haze */
uniform vec3 uBloomColor, uHaloColor;
uniform vec4 uFx;       /* sharpen, channel split, flash, light leak */
uniform vec2 uFx2;      /* glitch, infrared foliage */

float vnoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
               mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}

vec3 screenBlend(vec3 a, vec3 b) {
    return 1.0 - (1.0 - clamp(a, 0.0, 1.0)) * (1.0 - clamp(b, 0.0, 1.0));
}

void main() {
    vec2 uv = vUv;
    if (uFx2.x > 0.0) {
        float band = floor(uv.y * 42.0);
        if (hash(vec2(band, 7.0)) > 1.0 - uFx2.x * 0.22) {
            uv.x += (hash(vec2(band, 19.0)) - 0.5) * 0.09 * uFx2.x;
        }
    }

    vec3 src = texture2D(uImage, uv).rgb;
    if (uFx.y > 0.0) {
        vec2 off = vec2(uFx.y, uFx.y * 0.22) + (uv - 0.5) * uFx.y;
        src.r = texture2D(uImage, uv + off).r;
        src.b = texture2D(uImage, uv - off).b;
    }

    vec3 c = src;
    if (uFx.x > 0.0) {
        vec2 d = max(uRef, uTexel) * 1.2;
        vec3 near = (texture2D(uImage, uv + vec2(d.x, 0.0)).rgb + texture2D(uImage, uv - vec2(d.x, 0.0)).rgb
                   + texture2D(uImage, uv + vec2(0.0, d.y)).rgb + texture2D(uImage, uv - vec2(0.0, d.y)).rgb) * 0.25;
        c += (texture2D(uImage, uv).rgb - near) * uFx.x * 1.3;
    }
    vec3 glow = texture2D(uGlow, uv).rgb;
    c += (luma(src) - luma(glow)) * uLevels.w * 0.55;
    c = clamp(c, 0.0, 1.0);

    c = clamp(vec3(dot(c, uMixR), dot(c, uMixG), dot(c, uMixB)), 0.0, 1.0);
    if (uFx2.y > 0.0) {
        float leaf = clamp((src.g - max(src.r * 0.92, src.b)) * 6.0 + (src.g - src.b) * 0.8, 0.0, 1.0);
        vec3 pink = vec3(0.98, 0.20, 0.48) * (0.35 + luma(src) * 1.15);
        c = mix(c, pink, clamp(leaf * uFx2.y, 0.0, 1.0));
    }

    c *= pow(2.0, uTone.x);
    c *= vec3(1.0 + 0.18 * uColor.y, 1.0 + 0.02 * uColor.y, 1.0 - 0.18 * uColor.y);
    c *= vec3(1.0 + 0.06 * uColor.z, 1.0 - 0.10 * uColor.z, 1.0 + 0.06 * uColor.z);
    c = clamp(c, 0.0, 1.0);

    if (uTone.y >= 0.0) {
        c = mix(c, c * c * (3.0 - 2.0 * c), uTone.y);
    } else {
        c += (0.5 - c) * (-uTone.y) * 0.6;
    }
    float l = luma(c);
    c += uTone.z * (1.0 - l) * (1.0 - l) * 0.42 + uTone.w * l * l * 0.42;
    c = pow(clamp(c, 0.0, 1.0), vec3(uLevels.z));

    l = luma(c);
    float warm = clamp((c.r - c.b) * 2.5, 0.0, 1.0) * step(c.g, c.r + 0.02);
    float green = clamp((c.g - max(c.r, c.b)) * 6.0, 0.0, 1.0);
    float blue = clamp((c.b - c.r) * 3.0, 0.0, 1.0);
    float sat = uColor.x * mix(1.0, uHue.x, warm) * mix(1.0, uHue.y, green) * mix(1.0, uHue.z, blue);
    c = mix(vec3(l), c, sat);

    /* keep the original skin hue, with the new brightness */
    float skin = smoothstep(0.03, 0.14, src.r - src.g) * smoothstep(0.0, 0.06, src.g - src.b)
               * (1.0 - smoothstep(0.30, 0.50, src.r - src.b)) * smoothstep(0.18, 0.35, src.r);
    c = mix(c, src * (luma(clamp(c, 0.0, 1.0)) / max(luma(src), 0.02)), skin * uColor.w);
    c = clamp(c, 0.0, 1.0);

    if (uMono.w > 0.0) {
        c = mix(c, vec3(dot(c, uMono.rgb)), uMono.w);
    }

    l = luma(c);
    c += uShadowTint * (1.0 - smoothstep(0.0, 0.62, l));
    c += uMidTint * (1.0 - smoothstep(0.0, 0.50, abs(l - 0.48)));
    c += uHighTint * smoothstep(0.38, 1.0, l);

    if (uFx.z > 0.0) {
        vec2 q = (uv - vec2(0.5, 0.46)) * vec2(1.25, 1.0);
        float spot = 1.0 - smoothstep(0.08, 0.66, length(q));
        /* a flash lights what is near and dim, not the sky or a lamp */
        float dim = 1.0 - smoothstep(0.30, 0.85, luma(c));
        c *= 1.0 + uFx.z * (0.55 * spot * dim - 0.40 * (1.0 - spot));
        c = mix(c, screenBlend(c, vec3(0.16, 0.17, 0.19)), clamp(uFx.z * spot * dim, 0.0, 1.0));
    }

    if (uOptics.y > 0.0 || uOptics.z > 0.0) {
        vec3 high = texture2D(uHigh, uv).rgb;
        c = screenBlend(c, high * uBloomColor * uOptics.y);
        /* halation: strongest just outside the bright core */
        float ring = clamp(luma(high) * 2.4, 0.0, 1.0) * (1.0 - smoothstep(0.62, 0.95, luma(src)));
        c = screenBlend(c, uHaloColor * ring * uOptics.z);
    }
    if (uOptics.w > 0.0) {
        c = mix(c, screenBlend(c, glow * 0.85 + 0.06), uOptics.w);
    }

    if (uFx.w > 0.0) {
        float wave = sin(uv.y * 7.3 + 1.1) * 0.07 + sin(uv.y * 17.0) * 0.03;
        float left = 1.0 - smoothstep(0.0, 0.52, uv.x + wave);
        float corner = 1.0 - smoothstep(0.0, 0.66, distance(uv, vec2(1.03, 0.10)));
        float bottom = 1.0 - smoothstep(0.0, 0.34, 1.0 - uv.y + sin(uv.x * 6.0) * 0.06);
        vec3 leak = vec3(1.00, 0.20, 0.04) * left * (0.75 + 0.25 * sin(uv.y * 3.7))
                  + vec3(1.00, 0.56, 0.08) * corner * 0.85
                  + vec3(0.90, 0.06, 0.08) * bottom * 0.55;
        c = screenBlend(c, leak * uFx.w);
    }

    vec2 q = vUv - 0.5;
    c *= 1.0 - smoothstep(0.08, 0.52, dot(q, q)) * uOptics.x;
    if (uFx2.x > 0.0) {
        c *= 1.0 - uFx2.x * 0.14 * step(0.5, fract(vUv.y / (uRef.y * 5.0)));
    }

    c = uLevels.x + clamp(c, 0.0, 1.0) * (uLevels.y - uLevels.x);

    if (uGrain.x > 0.0) {
        vec2 p = vUv / (uRef * uGrain.y) + uSeed;
        float n = vnoise(p) - 0.5;
        vec3 tint = vec3(vnoise(p * 0.7 + 31.0), vnoise(p * 0.7 + 57.0), vnoise(p * 0.7 + 83.0)) - 0.5;
        float weight = 1.25 - 0.7 * smoothstep(0.35, 1.0, luma(c));
        c += mix(vec3(n), tint, uGrain.z) * uGrain.x * 2.0 * weight;
    }

    gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}
"""

# ---- used for video ----

COPY = _HEAD + """
void main() {
    gl_FragColor = vec4(texture2D(uImage, vUv).rgb, 1.0);
}
"""

JPEG_LIKE = _HEAD + """
uniform vec2 uQuality; /* x: 0..1 */

void main() {
    float loss = clamp(1.0 - uQuality.x, 0.0, 1.0);
    vec2 px = floor(vUv / uTexel);
    vec2 block = floor(px / 8.0) * 8.0;
    vec3 mean = 0.25 * (texture2D(uImage, (block + vec2(2.0, 2.0)) * uTexel).rgb
                      + texture2D(uImage, (block + vec2(6.0, 2.0)) * uTexel).rgb
                      + texture2D(uImage, (block + vec2(2.0, 6.0)) * uTexel).rgb
                      + texture2D(uImage, (block + vec2(6.0, 6.0)) * uTexel).rgb);
    vec3 c = texture2D(uImage, vUv).rgb;
    vec3 coarse = texture2D(uImage, (floor(px / 4.0) * 4.0 + 2.0) * uTexel).rgb;
    c = mix(c, vec3(luma(c)) + coarse - luma(coarse), loss);
    float levels = mix(96.0, 12.0, loss);
    vec3 detail = floor((c - mean) * levels + 0.5) / levels;
    gl_FragColor = vec4(clamp(mean + detail * (1.0 - 0.25 * loss), 0.0, 1.0), 1.0);
}
"""

PORTRAIT_AI = _HEAD + """
uniform sampler2D uGlow;
uniform sampler2D uHigh; /* ML Kit foreground-masked bitmap */
uniform vec2 uFeather;   /* x: edge softness, y: blur strength */
void main() {
    vec3 sharp = texture2D(uImage, vUv).rgb;
    vec3 soft = texture2D(uGlow, vUv).rgb;
    vec4 subject = texture2D(uHigh, vUv);
    float confidence = subject.a;
    float keep = smoothstep(0.10, 0.88, confidence);
    float blur = (1.0 - keep) * clamp(uFeather.y, 0.0, 1.0);
    gl_FragColor = vec4(mix(sharp, soft, blur), 1.0);
}
"""

# ---- upscale ----

# Edge preserving smoothing (small bilateral filter) at the source size.
UPSCALE_CLEAN = _HEAD + """
uniform vec2 uAmount; /* x: 0..1 */

void main() {
    vec3 c = texture2D(uImage, vUv).rgb;
    float sigma = 0.012 + 0.055 * uAmount.x;
    vec3 sum = c;
    float total = 1.0;
    for (int y = -1; y <= 1; y++) {
        for (int x = -1; x <= 1; x++) {
            if (x == 0 && y == 0) continue;
            vec3 n = texture2D(uImage, vUv + vec2(float(x), float(y)) * uTexel).rgb;
            vec3 d = n - c;
            float w = exp(-dot(d, d) / (2.0 * sigma * sigma)) * ((x == 0 || y == 0) ? 0.8 : 0.6);
            sum += n * w;
            total += w;
        }
    }
    gl_FragColor = vec4(mix(c, sum / total, min(1.0, 0.4 + uAmount.x)), 1.0);
}
"""

# Catmull-Rom resampling with anti-ringing. uTexel is the SOURCE texel.
UPSCALE_BICUBIC = _HEAD + """
vec3 at(vec2 index) { return texture2D(uImage, (index + 0.5) * uTexel).rgb; }

vec3 row(vec2 base, float y, vec4 w) {
    return at(base + vec2(-1.0, y)) * w.x + at(base + vec2(0.0, y)) * w.y
         + at(base + vec2(1.0, y)) * w.z + at(base + vec2(2.0, y)) * w.w;
}

vec4 weights(float f) {
    return vec4(f * (-0.5 + f * (1.0 - 0.5 * f)),
                1.0 + f * f * (-2.5 + 1.5 * f),
                f * (0.5 + f * (2.0 - 1.5 * f)),
                f * f * (-0.5 + 0.5 * f));
}

void main() {
    vec2 pos = vUv / uTexel - 0.5;
    vec2 base = floor(pos);
    vec2 f = pos - base;
    vec4 wx = weights(f.x);
    vec4 wy = weights(f.y);
    vec3 c = row(base, -1.0, wx) * wy.x + row(base, 0.0, wx) * wy.y
           + row(base, 1.0, wx) * wy.z + row(base, 2.0, wx) * wy.w;

    vec3 a = at(base);
    vec3 b = at(base + vec2(1.0, 0.0));
    vec3 d = at(base + vec2(0.0, 1.0));
    vec3 e = at(base + vec2(1.0, 1.0));
    vec3 lo = min(min(a, b), min(d, e));
    vec3 hi = max(max(a, b), max(d, e));
    c = mix(c, clamp(c, lo, hi), 0.8);
    gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}
"""

# Unsharp mask that follows the upscale factor, limited to the local value range
# so that edges get steeper without bright and dark halos around them.
UPSCALE_SHARPEN = _HEAD + """
uniform vec2 uAmount; /* x: 0..1, y: radius in pixels of this picture */

void main() {
    vec2 o = uTexel * uAmount.y;
    vec3 e = texture2D(uImage, vUv).rgb;
    vec3 sum = e * 4.0;
    vec3 lo = e;
    vec3 hi = e;
    for (int y = -1; y <= 1; y++) {
        for (int x = -1; x <= 1; x++) {
            if (x == 0 && y == 0) continue;
            vec3 n = texture2D(uImage, vUv + vec2(float(x), float(y)) * o).rgb;
            sum += n * ((x == 0 || y == 0) ? 2.0 : 1.0);
            lo = min(lo, n);
            hi = max(hi, n);
        }
    }
    /* one detail value for all channels: no coloured fringes */
    float detail = luma(e - sum / 16.0);
    float k = mix(0.3, 2.2, uAmount.x);
    vec3 c = e + detail * k;
    c = clamp(c, lo - 0.025, hi + 0.025);
    gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}
"""


# Approximate portrait mask for Portrait Lite. The central ellipse is kept sharp;
# the rest receives a continuously adjustable Gaussian blur.
PORTRAIT = _HEAD + """
uniform sampler2D uGlow;
uniform vec4 uFocus;   /* center x/y, ellipse radii x/y */
uniform vec2 uFeather; /* edge softness, blur strength */
void main() {
    vec3 sharp = texture2D(uImage, vUv).rgb;
    vec3 soft = texture2D(uGlow, vUv).rgb;
    vec2 p = (vUv - uFocus.xy) / max(uFocus.zw, vec2(0.001));
    float distanceFromFocus = length(p);
    float keep = 1.0 - smoothstep(1.0 - uFeather.x, 1.0 + uFeather.x, distanceFromFocus);
    float blur = (1.0 - keep) * clamp(uFeather.y, 0.0, 1.0);
    gl_FragColor = vec4(mix(sharp, soft, blur), 1.0);
}
"""
