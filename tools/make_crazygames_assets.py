"""Makes the CrazyGames store covers and preview videos from the real game (no editing by hand).

    .venv/bin/python tools/make_crazygames_assets.py

Writes to dist/crazygames_assets/:
    cover_landscape_1920x1080.png, cover_portrait_800x1200.png, cover_square_800x800.png
    video_landscape.mp4 (1920x1080), video_portrait.mp4 (1080x1620)

CrazyGames rules this follows (docs.crazygames.com/requirements/game-covers):
  covers: exact sizes, no borders, the game title is the ONLY text (so no tagline, no name tags)
  videos: 15-20 s, under 50 MB, no sound, open on the static cover, no black bars, no cursor
Needs ffmpeg.
"""
import os
import random
import subprocess
import sys

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import pygame  # noqa: E402
from pygame.math import Vector2  # noqa: E402

TICKS = [10000]
pygame.time.get_ticks = lambda: TICKS[0]          # our own clock: record faster than real time

from part1_engine import renderer  # noqa: E402
from part1_engine.app import App  # noqa: E402
from part1_engine.bot import Bot  # noqa: E402
from part4_ui.screens import draw_logo  # noqa: E402

OUT = "dist/crazygames_assets/"
NO_TAG = pygame.Surface((1, 1), pygame.SRCALPHA)


def shade(s, vertical, frac):
    """Darken one edge so the title stays readable."""
    w, h = s.get_size()
    n = int((h if vertical else w) * frac)
    o = pygame.Surface((w, h), pygame.SRCALPHA)
    for k in range(n):
        a = int(210 * (1 - k / n) ** 1.6)
        pygame.draw.line(o, (10, 12, 26, a), (0, k) if vertical else (k, 0), (w, k) if vertical else (k, h))
    s.blit(o, (0, 0))


def make_covers(app, map_id="canyon", seed=4242):
    """A staged fight (3 tanks shooting, an explosion) with the logo on the darker side."""
    random.seed(5)
    app.start_game("local", map_id, bots=3, rules="tdm", seed=seed)
    g = app.screen
    g.phase = "playing"
    blockers = [o.rect for o in g.map.objects if o.alive]
    best = None
    for gx in range(420, g.map.bounds.width - 420, 24):         # an open spot with scenery around it
        for gy in range(360, g.map.bounds.height - 360, 24):
            p = Vector2(gx, gy)
            if sum(1 for r in blockers if Vector2(r.center).distance_to(p) < 120):
                continue
            far = sum(1 for r in blockers if 120 <= Vector2(r.center).distance_to(p) < 230)
            score = far - abs(p.x - g.map.bounds.centerx) * 0.002
            if best is None or score > best[0]:
                best = (score, p)
    c = best[1]
    red, blue, green, yellow = (g.find_tank(i) for i in (1, 2, 3, 4))
    for tank, (dx, dy), ang in [(red, (95, 5), 180), (blue, (-85, -25), -10), (green, (5, 70), -70), (yellow, (400, 400), 0)]:
        tank.pos = c + Vector2(dx, dy)
        tank.rect.center = tank.pos
        tank.hull_angle = tank.target_angle = ang
    for tank, target in ((red, blue), (blue, red), (green, red)):
        tank.barrel_angle = Vector2(1, 0).angle_to(target.pos - tank.pos)
        tank.aim = Vector2(1, 0).rotate(tank.barrel_angle)
    red.give_weapon("rocket")
    blue.give_weapon("machinegun")
    green.give_weapon("cannon")
    for tank in (red, blue, green):
        g.projectiles.extend(tank.shoot(TICKS[0]))
    for _ in range(14):
        TICKS[0] += 16
        g.update_projectiles()
        g.fx.update(TICKS[0])
    for tank in (blue, green):
        g.projectiles.extend(tank.shoot(TICKS[0] + 500))
    g.explode(blue.pos + Vector2(-18, 8), 30, 0, 1, 1.4)
    g.present_events(g.events)
    g.events = []
    for _ in range(8):
        TICKS[0] += 16
        g.fx.update(TICKS[0])
    g.fx.texts = []                              # no floating text on a cover
    red.health, blue.health = 60, 35

    def render(dx, dy, zoom):
        g.camera.x, g.camera.y, g.camera.zoom = c.x + dx, c.y + dy, zoom
        s = pygame.Surface((1280, 720))
        renderer.draw_world(g, s)
        return s

    land = pygame.transform.scale(render(-95, 0, 2.6), (1920, 1080))
    shade(land, False, 0.45)
    draw_logo(land, (420, 470), 0, 2.2, tagline=False)
    port = pygame.transform.scale(render(10, -100, 2.2).subsurface((380, 0, 480, 720)), (800, 1200))
    shade(port, True, 0.42)
    draw_logo(port, (400, 230), 0, 1.9, tagline=False)
    sq = pygame.transform.scale(render(5, -85, 2.6).subsurface((280, 0, 720, 720)), (800, 800))
    shade(sq, True, 0.42)
    draw_logo(sq, (480, 290), 0, 1.35, tagline=False)   # below and right of the store label (top-left)
    pygame.image.save(land, OUT + "cover_landscape_1920x1080.png")
    pygame.image.save(port, OUT + "cover_portrait_800x1200.png")
    pygame.image.save(sq, OUT + "cover_square_800x800.png")
    g.close()
    return land, port


def ffmpeg(path, size):
    return subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % size,
         "-r", "30", "-i", "-", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
         "-movflags", "+faststart", path], stdin=subprocess.PIPE)


def start_match(app, map_id, seed):
    random.seed(seed)
    app.start_game("local", map_id, bots=3, rules="tdm", seed=seed)
    g = app.screen
    g.bots[1] = Bot(1, skill=0.95)            # a strong bot drives P1; the camera follows P1
    g.camera.world = g.map.bounds.inflate(-420, -420)   # video: never show the dark map edge

    def step():
        TICKS[0] += 1000 // 60
        g.update_screen()
    for _ in range(60 * 9):                    # skip the countdown and the first crate grab
        step()
    return g, step


def action_score(app, map_id, seed):
    """How much happens near P1 in the 18 s we would record (kills + how far P1 drives)."""
    g, step = start_match(app, map_id, seed)
    me = g.find_tank(1)
    before = sum(g.scoreboard.kills.values())
    moved, last = 0.0, Vector2(me.pos)
    for i in range(60 * 18):
        step()
        if i % 30 == 0:
            moved += me.pos.distance_to(last)
            last = Vector2(me.pos)
    kills = sum(g.scoreboard.kills.values()) - before
    g.close()
    return kills * 6 + g.scoreboard.kills.get(1, 0) * 6 + moved / 800     # fights matter most


def make_videos(app, land_cover, port_cover, map_id, seed):
    """1 s on the cover, then 18 s of a real match."""
    g, step = start_match(app, map_id, seed)
    before = dict(g.scoreboard.kills)
    land = ffmpeg(OUT + "video_landscape.mp4", (1920, 1080))
    port = ffmpeg(OUT + "video_portrait.mp4", (1080, 1620))
    port_cover = pygame.transform.smoothscale(port_cover, (1080, 1620))
    for _ in range(30):                        # opening frame = the static cover
        land.stdin.write(pygame.image.tobytes(land_cover, "RGB"))
        port.stdin.write(pygame.image.tobytes(port_cover, "RGB"))
    full = pygame.Surface((1280, 720))
    world = pygame.Surface((1280, 720))
    for _ in range(30 * 18):
        step()
        step()                                 # 60 updates a second, 30 video frames a second
        dice = random.getstate()               # drawing must not change the match we picked
        g.draw(full)                           # landscape: the game as players see it
        renderer.draw_world(g, world)          # portrait: the world only (the HUD is made for 16:9)
        random.setstate(dice)
        land.stdin.write(pygame.image.tobytes(pygame.transform.scale(full, (1920, 1080)), "RGB"))
        me = g.find_tank(1)                    # portrait: a 480 px wide slice that keeps P1 in it
        x = g.camera.to_view(me.pos.x, me.pos.y)[0] * g.camera.zoom if me is not None else 640
        crop = world.subsurface((max(0, min(800, round(x - 240))), 0, 480, 720))
        port.stdin.write(pygame.image.tobytes(pygame.transform.scale(crop, (1080, 1620)), "RGB"))
    for p in (land, port):
        p.stdin.close()
        p.wait()
    print("kills during the video:", {k: v - before.get(k, 0) for k, v in g.scoreboard.kills.items()})
    g.close()


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    renderer._name_tag = lambda *a: NO_TAG     # covers and videos: no "P1"/"BOT 2" tags
    app = App()
    land_cover, port_cover = make_covers(app)
    # try a few matches and record the one with the most action
    tries = [(m, seed) for m in ("valley", "canyon", "frost", "scrap") for seed in (11, 23, 37, 51, 67, 83)]
    scored = sorted(((action_score(app, m, seed), m, seed) for m, seed in tries), reverse=True)
    print("best matches:", [(round(sc, 1), m, seed) for sc, m, seed in scored[:3]])
    make_videos(app, land_cover, port_cover, scored[0][1], scored[0][2])
    print("done ->", OUT)
