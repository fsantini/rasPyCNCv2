# Splits the movements of a job into pieces that follow an uneven surface.
# Everything here is in mm and in absolute work coordinates.

import math


class Line:
    def __init__(self, start, end):
        self.start = start
        self.end = end
        self.length = math.hypot(end[0] - start[0], end[1] - start[1])  # in XY

    def point(self, t):
        if t >= 1:
            return self.end
        return tuple(a + t * (b - a) for a, b in zip(self.start, self.end))

    def crossings(self, axis, value):
        """The values of t where the coordinate (0: x, 1: y) has this value"""
        a, b = self.start[axis], self.end[axis]
        return [(value - a) / (b - a)] if a != b else []


class Arc:
    """An arc in the XY plane, also helical"""

    SAME_ANGLE = 5e-7  # Grbl considers it a full circle

    def __init__(self, start, end, center, clockwise):
        self.start = start
        self.end = end
        self.center = center
        self.radius = math.hypot(start[0] - center[0], start[1] - center[1])
        self.endRadius = math.hypot(end[0] - center[0], end[1] - center[1])
        self.angle = math.atan2(start[1] - center[1], start[0] - center[0])
        travel = math.atan2(end[1] - center[1], end[0] - center[0]) - self.angle
        if clockwise:
            while travel >= -self.SAME_ANGLE:
                travel -= 2 * math.pi
        else:
            while travel <= self.SAME_ANGLE:
                travel += 2 * math.pi
        self.travel = travel
        self.length = abs(travel) * self.radius

    def point(self, t):
        if t >= 1:
            return self.end
        angle = self.angle + t * self.travel
        radius = self.radius + t * (self.endRadius - self.radius)
        return (self.center[0] + radius * math.cos(angle), self.center[1] + radius * math.sin(angle),
                self.start[2] + t * (self.end[2] - self.start[2]))

    def crossings(self, axis, value):
        c = (value - self.center[axis]) / self.radius
        if abs(c) > 1:
            return []
        angles = (math.acos(c), -math.acos(c)) if axis == 0 else (math.asin(c), math.pi - math.asin(c))
        result = []
        for angle in angles:
            t = ((angle - self.angle) / self.travel) % abs(2 * math.pi / self.travel)
            result.append(t)
        return result


def radiusCenter(start, end, radius, clockwise):
    """The center of an arc given with R, as calculated by Grbl, or None if it is impossible"""
    x, y = end[0] - start[0], end[1] - start[1]
    distance = math.hypot(x, y)
    h = 4 * radius * radius - distance * distance
    if h < 0 or distance == 0:
        return None
    h = -math.sqrt(h) / distance
    if not clockwise:
        h = -h
    if radius < 0:
        h = -h
    return start[0] + 0.5 * (x - y * h), start[1] + 0.5 * (y + x * h)


MIN_LENGTH = 0.05  # mm. Shorter arcs could become a full circle when their coordinates are rounded
MAX_ERROR = 0.005  # mm, between the surface and the straight pieces


def splitPath(path, height, xLines, yLines):
    """The end points of the pieces, with z on the surface: height(x, y) + the z of the path. The surface bends at the
    lines of the grid, between them the pieces only need to be as short as required by MAX_ERROR"""
    if path.length <= 2 * MIN_LENGTH:
        x, y, z = path.end
        return [(x, y, z + height(x, y))]
    gap = MIN_LENGTH / path.length
    cuts = [0.0]
    for t in sorted([t for x in xLines for t in path.crossings(0, x)] + [t for y in yLines for t in path.crossings(1, y)]):
        if t - cuts[-1] >= gap and t <= 1 - gap:
            cuts.append(t)
    cuts.append(1.0)

    def heightAt(t):
        return height(*path.point(t)[:2])

    def subdivide(t0, h0, t1, h1, result):
        if (t1 - t0) / 2 > gap and any(
                abs(heightAt(t0 + f * (t1 - t0)) - (h0 + f * (h1 - h0))) > MAX_ERROR for f in (0.25, 0.5, 0.75)):
            middle = (t0 + t1) / 2
            h = heightAt(middle)
            subdivide(t0, h0, middle, h, result)
            subdivide(middle, h, t1, h1, result)
        else:
            x, y, z = path.point(t1)
            result.append((x, y, z + h1))

    points = []
    for t0, t1 in zip(cuts, cuts[1:]):
        subdivide(t0, heightAt(t0), t1, heightAt(t1), points)
    return points
