# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Dynamic (view-dependent) display tessellation: the error metric, the levels and the decisions."""
import math

DEFAULT_PIXEL_ERROR = 0.5
MIN_PIXEL_ERROR = 0.1
MAX_PIXEL_ERROR = 4.0
ANGLE_PIXELS = 2.0
ANGLE_FINE = 28.5
ANGLE_COARSE = 60.0
DEFAULT_TRIANGLE_CAP = 400000
MIN_TRIANGLE_CAP = 1000
COARSEN_GAIN = 0.5
DEVIATION_MIN, DEVIATION_MAX = 0.01, 100.0
ANGLE_MIN_PROP, ANGLE_MAX_PROP = 1.0, 180.0
NEAR_EPS = 1e-6


class Camera(object):
    __slots__ = ("eye", "direction", "up", "right", "ortho", "height", "angle", "width_px",
                 "height_px", "near")

    def __init__(self, eye, direction, up, ortho, height=None, angle=None, width_px=1, height_px=1,
                 near=0.0):
        self.eye = tuple(float(v) for v in eye)
        self.direction = _unit(direction)
        up = _unit(up)
        right = _cross(self.direction, up)
        self.right = _unit(right)
        self.up = _cross(self.right, self.direction)
        self.ortho = bool(ortho)
        self.height = None if height is None else float(height)
        self.angle = None if angle is None else float(angle)
        self.width_px = max(1, int(width_px))
        self.height_px = max(1, int(height_px))
        self.near = max(0.0, float(near or 0.0))

    def short_side(self):
        return float(min(self.width_px, self.height_px))

    def signature(self, digits=6):
        r = lambda t: tuple(round(v, digits) for v in t)
        return (self.ortho, r(self.eye), r(self.direction), r(self.up),
                None if self.height is None else round(self.height, digits),
                None if self.angle is None else round(self.angle, digits),
                self.width_px, self.height_px)


def _unit(v):
    v = tuple(float(x) for x in v)
    n = math.sqrt(sum(x * x for x in v))
    return v if n == 0 else tuple(x / n for x in v)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def pixel_size(camera, center, radius):
    if camera.ortho:
        return max(camera.height, 1e-12) / camera.short_side()
    rel = tuple(c - e for c, e in zip(center, camera.eye))
    depth = _dot(rel, camera.direction) - float(radius)
    depth = max(depth, camera.near, NEAR_EPS)
    return 2.0 * depth * math.tan(camera.angle / 2.0) / camera.short_side()


def in_view(camera, center, radius):
    rel = tuple(c - e for c, e in zip(center, camera.eye))
    x = _dot(rel, camera.right)
    y = _dot(rel, camera.up)
    z = _dot(rel, camera.direction)
    aspect = camera.width_px / float(camera.height_px)
    if camera.ortho:
        half_short = camera.height / 2.0
        half_w, half_h = (half_short * aspect, half_short) if aspect >= 1.0 else \
            (half_short, half_short / aspect)
        return abs(x) <= half_w + radius and abs(y) <= half_h + radius
    if z + radius <= 0.0:
        return False
    t_short = math.tan(camera.angle / 2.0)
    t_w, t_h = (t_short * aspect, t_short) if aspect >= 1.0 else (t_short, t_short / aspect)

    for t, c in ((t_w, x), (t_h, y)):
        if (abs(c) - t * z) / math.sqrt(1.0 + t * t) > radius:
            return False
    return True


def screen_diameter(camera, center, radius):
    return 2.0 * float(radius) / pixel_size(camera, center, radius)


def centrality(camera, center):
    rel = tuple(c - e for c, e in zip(center, camera.eye))
    x, y, z = _dot(rel, camera.right), _dot(rel, camera.up), _dot(rel, camera.direction)
    if camera.ortho:
        half = camera.height / 2.0
    else:
        half = max(z, NEAR_EPS) * math.tan(camera.angle / 2.0)
    aspect = camera.width_px / float(camera.height_px)
    hx = half * max(aspect, 1.0)
    hy = half * max(1.0 / aspect, 1.0)
    return min(1.0, math.sqrt((x / hx) ** 2 + (y / hy) ** 2) / math.sqrt(2.0))


def level_for(pixel):
    return int(math.floor(math.log(max(pixel, 1e-12), 2.0)))


def level_pixel(level):
    return 2.0 ** int(level)


def level_of_tolerance(tau, eps=DEFAULT_PIXEL_ERROR):
    return math.log(max(float(tau), 1e-12) / max(float(eps), 1e-12), 2.0)


def tolerance(level, eps=DEFAULT_PIXEL_ERROR):
    return float(eps) * level_pixel(level)


def angle(level, radius, eps_angle=ANGLE_PIXELS, fine=ANGLE_FINE, coarse=ANGLE_COARSE):
    radius = max(float(radius), 1e-9)
    ratio = 1.0 - eps_angle * level_pixel(level) / radius
    if ratio <= -1.0:
        value = 180.0
    else:
        value = math.degrees(2.0 * math.acos(max(-1.0, min(1.0, ratio))))
    return max(fine, min(coarse, value))


def deviation_for(tau, extent_sum, minimum=DEVIATION_MIN):
    extent_sum = max(float(extent_sum), 1e-9)
    dev = 300.0 * float(tau) / extent_sum
    dev = max(max(minimum, DEVIATION_MIN), min(DEVIATION_MAX, dev))
    return dev, extent_sum / 300.0 * dev


def static_tolerance(deviation, extent_sum):
    return float(extent_sum) / 300.0 * float(deviation)


class Params(object):
    __slots__ = ("level", "tau", "deviation", "angular")

    def __init__(self, level, tau, deviation, angular):
        self.level, self.tau, self.deviation, self.angular = level, tau, deviation, angular

    def as_tuple(self):
        return (self.level, round(self.tau, 9), round(self.deviation, 6), round(self.angular, 4))

    def __repr__(self):
        return "Params(l=%s tau=%.4g dev=%.4g A=%.3g)" % self.as_tuple()


def params(level, radius, extent_sum, eps=DEFAULT_PIXEL_ERROR, min_deviation=DEVIATION_MIN):
    dev, tau = deviation_for(tolerance(level, eps), extent_sum, min_deviation)
    return Params(int(level), tau, dev, angle(level, radius))


def predict_triangles(ref_tris, ref_tau, ref_angle, tau, angular):
    ref_tris = max(1.0, float(ref_tris))
    f_tau = float(ref_tau) / max(float(tau), 1e-12)
    f_ang = (float(ref_angle) / max(float(angular), 1e-9)) ** 2
    return ref_tris * max(f_tau, f_ang)


def predict_triangles_likely(ref_tris, ref_tau, ref_angle, tau, angular):
    ref_tris = max(1.0, float(ref_tris))
    f_tau = float(ref_tau) / max(float(tau), 1e-12)
    f_ang = (float(ref_angle) / max(float(angular), 1e-9)) ** 2
    return ref_tris * max(f_tau ** 0.75 if f_tau > 1.0 else f_tau, f_ang ** 0.75 if f_ang > 1.0 else f_ang)


def needed_level(pixels):
    if not pixels:
        return None
    return level_for(min(pixels))


def decide(current, need, slack=1e-6):
    if need is None or current is None:
        return None
    if need < current - slack:
        return need
    if need >= current + 2 - slack:
        return need - 1
    return None


def decide_from_static(need, static_tau, static_angle, radius, extent_sum, static_tris,
                       eps=DEFAULT_PIXEL_ERROR, min_deviation=DEVIATION_MIN):
    if need is None:
        return None
    p = params(need, radius, extent_sum, eps, min_deviation)
    if static_tau > p.tau * (1.0 + 1e-6):
        return need
    q = params(need - 1, radius, extent_sum, eps, min_deviation)
    predicted = predict_triangles(static_tris, static_tau, static_angle, q.tau, q.angular)
    if static_tris > 0 and predicted <= static_tris * COARSEN_GAIN:
        return need - 1
    return None


def cap_level(level, radius, extent_sum, ref, cap, eps=DEFAULT_PIXEL_ERROR, min_deviation=DEVIATION_MIN,
              max_steps=24):
    tris, tau0, ang0 = ref
    for step in range(max_steps):
        p = params(level + step, radius, extent_sum, eps, min_deviation)
        n = predict_triangles(tris, tau0, ang0, p.tau, p.angular)
        if n <= cap or step == max_steps - 1:
            return level + step, n
    return level, None


def priority(diameter_px, central):
    return float(diameter_px) / (1.0 + 2.0 * float(central))


def clamp_pixel_error(value):
    try:
        value = float(value)
    except Exception:
        return DEFAULT_PIXEL_ERROR
    return max(MIN_PIXEL_ERROR, min(MAX_PIXEL_ERROR, value))
