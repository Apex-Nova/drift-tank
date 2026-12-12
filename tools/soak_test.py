"""Soak test: plays many full matches headless (no window, fast clock) and reports every crash
and every impossible state it sees. Run it after any change:

    .venv/bin/python tools/soak_test.py            # local + LAN scenarios
    .venv/bin/python tools/soak_test.py --online   # also an online room through the real relay

Exit code 0 = everything passed. Each scenario prints one line: PASS / FAIL + what went wrong.
"""
import base64
import json
import math
import os
import socket
import struct
import sys
import threading
import time
import traceback

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import pygame  # noqa: E402
import tempfile  # noqa: E402
from shared import resources  # noqa: E402

# matches here earn XP: save it to a scratch file, never the real player's settings
resources._PREFS_FILE = os.path.join(tempfile.mkdtemp(), "prefs.json")

# ---- one simulated clock for everything (matches run much faster than real time) ----
CLOCK = [100000]
pygame.time.get_ticks = lambda: CLOCK[0]

from part1_engine.app import App  # noqa: E402
from part1_engine.bot import Bot  # noqa: E402
from part1_engine.game import Game  # noqa: E402
from part1_engine import network  # noqa: E402
from part3_world.maps import MAPS  # noqa: E402

FRAME_MS = 1000 // 60
results = []


def tick(*games, draw_every=6, surface=None, frames=1):
    for _ in range(frames):
        CLOCK[0] += FRAME_MS
        for g in games:
            g.update_screen()
        if surface is not None and CLOCK[0] // FRAME_MS % draw_every == 0:
            for g in games:
                g.draw(surface)


def check_world(g, problems):
    """Invariants every frame should keep."""
    b = g.map.bounds.inflate(80, 80)
    for t in g.tanks:
        if not (math.isfinite(t.pos.x) and math.isfinite(t.pos.y)):
            problems.add("tank %d position is not a number" % t.player_id)
        elif t.alive and not b.collidepoint(t.pos):
            problems.add("tank %d left the map at %s" % (t.player_id, (round(t.pos.x), round(t.pos.y))))
        if t.health > t.max_health or (t.alive and t.health <= 0):
            problems.add("tank %d health %s while alive=%s" % (t.player_id, t.health, t.alive))
        if t.weapon is not None and t.ammo <= 0:
            problems.add("tank %d holds %s with 0 ammo" % (t.player_id, t.weapon))


def scenario(name):
    def wrap(fn):
        def run():
            problems = set()
            start = time.time()
            try:
                fn(problems)
            except Exception:
                problems.add("CRASH: " + traceback.format_exc().strip().splitlines()[-1] + "\n" +
                             "".join(traceback.format_exc().splitlines(True)[-6:-1]))
            results.append((name, sorted(problems), time.time() - start))
            print("%-46s %s  (%.1fs)" % (name, "PASS" if not problems else "FAIL", time.time() - start), flush=True)
            for p in sorted(problems):
                print("      - " + p.replace("\n", "\n        "), flush=True)
        return run
    return wrap


# ------------------------------------------------------------------ scenarios
def full_local_match(map_id, rules):
    @scenario("local %s on %s: full match" % (rules.upper(), map_id))
    def run(problems):
        app = App()
        app.start_game("local", map_id, bots=3, rules=rules)
        g = app.screen
        g.bots[1] = Bot(1, skill=0.9)                 # a bot drives the player too
        surf = pygame.Surface(app.window.get_size())
        for i in range(60 * 60 * 6):                  # up to 6 simulated minutes
            tick(g, surface=surf)
            check_world(g, problems)
            if g.phase == "over":
                break
        if g.phase != "over":
            problems.add("match did not end in 6 minutes (phase=%s)" % g.phase)
        elif rules == "br" and g.winner is None and any(t.alive for t in g.tanks):
            problems.add("BR ended with no winner while tanks are alive")
        # play again on a fresh map, then leave
        g.start_match()
        tick(g, surface=surf, frames=240)
        check_world(g, problems)
        g.leave()
        app.step()
    return run


@scenario("pause, resume, spectate after death")
def pause_and_spectate(problems):
    app = App()
    app.start_game("local", "frost", bots=3, rules="br")
    g = app.screen
    tick(g, frames=300)
    g.paused = True
    before = [tuple(t.pos) for t in g.tanks]
    tick(g, frames=120)
    if g.mode == "local" and [tuple(t.pos) for t in g.tanks] != before:
        problems.add("tanks moved while paused")
    g.paused = False
    me = g.find_tank(1)
    me.take_damage(999, CLOCK[0])
    tick(g, frames=120)
    if me.alive:
        problems.add("player still alive after 999 damage")
    g.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=0, unicode="", scancode=0))
    tick(g, frames=30)
    g.leave()


def ws_connect(port, path):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET %s HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, key)).encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += s.recv(4096)
    rest = [buf.split(b"\r\n\r\n", 1)[1]]

    def rx(n):
        while len(rest[0]) < n:
            d = s.recv(65536)
            if not d:
                raise EOFError
            rest[0] += d
        d, rest[0] = rest[0][:n], rest[0][n:]
        return d

    def recv():
        b0, b1 = rx(2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", rx(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", rx(8))[0]
        return rx(n).decode()

    def send(text):
        p = text.encode()
        m = os.urandom(4)
        h = bytearray([0x81])
        if len(p) < 126:
            h.append(0x80 | len(p))
        else:
            h.append(0x80 | 126)
            h += struct.pack(">H", len(p))
        s.sendall(bytes(h) + m + bytes(b ^ m[i % 4] for i, b in enumerate(p)))
    return s, recv, send


@scenario("LAN host + laptop + phone app + controller")
def lan_everyone(problems):
    app = App()
    err = app.start_game("host", "scrap", bots=0, rules="tdm")
    if err:
        problems.add("could not host: " + err)
        return
    host = app.screen
    surf = pygame.Surface(app.window.get_size())
    laptop = Game(mode="join", host_ip="127.0.0.1", name="LAPTOP",
                  prefs={"progress": {"xp": 99999, "paint": "gold"}})          # a high level, gold paint
    s_game, recv_game, send_game = ws_connect(8080, "/game")
    welcome = json.loads(recv_game())
    s_pad, recv_pad, send_pad = ws_connect(8080, "/")
    pad_welcome = json.loads(recv_pad())
    states = [0]

    def reader():
        while True:
            try:
                if json.loads(recv_game()).get("type") == "state":
                    states[0] += 1
            except Exception:
                return
    threading.Thread(target=reader, daemon=True).start()
    tick(host, laptop, frames=30)
    ids = host.network.connected_ids()
    if len(ids) != 3:
        problems.add("host sees %d players, expected 3 (laptop, phone app, controller)" % len(ids))
    if welcome.get("type") != "welcome" or pad_welcome.get("t") != "welcome":
        problems.add("missing welcome message")
    # lobby: start must wait for READY
    host.begin_match()
    if host.phase != "lobby":
        problems.add("match started before everyone pressed READY")
    laptop.ready = True
    for i in range(30):
        send_game(json.dumps({"move_x": 0, "move_y": 0, "aim_angle": None, "shoot": False, "ready": True}))
        tick(host, laptop)
        time.sleep(0.002)
    host.begin_match()
    if host.phase != "countdown":
        problems.add("START did not work once everyone was READY (phase=%s)" % host.phase)
    for i in range(60 * 30):
        if i % 4 == 0:
            send_game(json.dumps({"move_x": 1, "move_y": 0.3, "aim_angle": 45, "shoot": True}))
            send_pad(json.dumps({"mx": -1, "my": 0, "ax": 1, "ay": 0, "fire": True}))
        tick(host, laptop, surface=surf)
        check_world(host, problems)
        if i % 200 == 0:
            time.sleep(0.01)
    if laptop.phase != host.phase:
        problems.add("laptop phase %s != host phase %s" % (laptop.phase, host.phase))
    painted = host.find_tank(laptop.my_id)
    if painted is None or getattr(painted, "paint", None) != "gold":
        problems.add("the laptop's gold paint did not reach the host (%s)" % getattr(painted, "paint", None))
    seen = laptop.find_tank(laptop.my_id)
    if seen is None or getattr(seen, "paint", None) != "gold":
        problems.add("the laptop does not see its own gold paint")
    if states[0] < 50:
        problems.add("phone app received only %d state updates" % states[0])
    # phone app leaves, laptop leaves, then rejoins
    s_game.close()
    s_pad.close()
    laptop.leave()
    for i in range(60):
        tick(host)
        time.sleep(0.003)
    if host.network.connected_ids():
        problems.add("players still listed after leaving: %s" % host.network.connected_ids())
    laptop2 = Game(mode="join", host_ip="127.0.0.1", name="AGAIN")
    tick(host, laptop2, frames=60)
    if not host.network.connected_ids():
        problems.add("rejoin failed")
    laptop2.leave()
    host.leave()
    app.step()


@scenario("online room through the relay (desktop)")
def online_room(problems):
    app = App()
    err = app.start_game("host", "valley", bots=1, online=True)
    if err:
        problems.add("could not host online: " + err)
        return
    host = app.screen
    for i in range(30):
        tick(host)
        time.sleep(0.01)
    code = host.network.ip
    friend = Game(mode="join", host_ip=code, name="FRIEND")
    friend.ready = True
    for i in range(200):
        tick(host, friend)
        time.sleep(0.005)
    host.begin_match()
    for i in range(600):
        tick(host, friend)
        if i % 50 == 0:
            time.sleep(0.02)
    if host.phase not in ("countdown", "playing"):
        problems.add("online match did not start (host phase=%s)" % host.phase)
    for i in range(40):                       # let the last state arrive over the real network
        host.update_screen()
        friend.update_screen()
        time.sleep(0.03)
    if friend.phase != host.phase:
        problems.add("friend phase %s != host phase %s" % (friend.phase, host.phase))
    friend.leave()
    host.leave()
    app.step()


@scenario("progression: XP, levels, paints, daily challenge, saving")
def progression(problems):
    import datetime
    from part4_ui import progress
    prefs = {}
    p = progress.get(prefs)
    if progress.level_of(0)[0] != 1 or p["paint"] != "factory":
        problems.add("a new player should be level 1 with the factory paint")
    r = progress.award(prefs, kills=2, crates=3, won=True)
    if r["gained"] != 40 + 2 * 25 + 3 * 5 + 100 + 50:
        problems.add("XP for a win with 2 kills, 3 crates on day 1 was %d" % r["gained"])
    if r["level"] != 2 or "RACING STRIPES" not in r["new_paints"]:
        problems.add("255 XP should reach level 2 and unlock RACING STRIPES (got %s)" % r)
    r2 = progress.award(prefs, kills=0, crates=0, won=False)
    if any("STREAK" in label for label, _ in r2["lines"]):
        problems.add("the day-streak bonus was given twice on the same day")
    # yesterday -> today keeps the streak going
    p["last_day"] = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    progress.award(prefs, 0, 0, False)
    if p["streak"] != 2:
        problems.add("playing on two days in a row should make a 2-day streak (got %d)" % p["streak"])
    # a new day gets a new challenge record
    p["daily"]["day"] = "2000-01-01"
    if progress.get(prefs)["daily"]["day"] != progress.today():
        problems.add("the daily challenge did not reset on a new day")
    # completing today's challenge pays once
    text, have, target, done = progress.challenge_status(prefs)
    for _ in range(12):
        progress.award(prefs, kills=3, crates=6, won=True)
    if not progress.challenge_status(prefs)[3]:
        problems.add("12 big wins did not complete today's challenge: " + text)
    paid = sum(1 for _ in range(3) for label, _ in progress.award(prefs, 3, 6, True)["lines"] if label == "DAILY CHALLENGE")
    if paid:
        problems.add("the daily challenge paid out again after it was done")
    # a locked paint can't be equipped, an unlocked one stays
    p["paint"] = "royal"
    lvl = progress.level_of(p["xp"])[0]
    if lvl < 15 and progress.get(prefs)["paint"] != "factory":
        problems.add("a locked paint stayed equipped")
    # saved and loaded back (desktop file here, localStorage on the web)
    resources.save_prefs(prefs)
    if resources.load_prefs().get("progress", {}).get("xp") != p["xp"]:
        problems.add("progress was not saved and loaded back")
    # a real match awards XP once, at the end
    app = App()
    app.prefs = {}
    app.start_game("local", "frost", bots=3, rules="br")
    g = app.screen
    g.bots[1] = Bot(1, skill=0.9)
    for _ in range(60 * 60 * 6):
        tick(g)
        if g.phase == "over":
            break
    tick(g, frames=30)
    if not g.reward or g.reward["gained"] < progress.XP_PLAYED:
        problems.add("finishing a match gave no XP (reward=%s)" % g.reward)
    xp = progress.get(app.prefs)["xp"]
    if xp != g.reward["gained"]:
        problems.add("the match XP did not reach the player's saved progress (%d vs %d)" % (xp, g.reward["gained"]))
    tick(g, frames=60)
    if progress.get(app.prefs)["xp"] != xp:
        problems.add("XP was given more than once for one match")
    g.leave()
    app.step()


@scenario("CrazyGames: autostart, invite, instant multiplayer")
def crazygames_flow(problems):
    """App.crazygames() with a pretend SDK (the real one only exists in the browser)."""
    from shared import web
    from part4_ui.screens import JoinScreen, MainMenu
    saved = {k: getattr(web, k) for k in ("cg_ready", "cg_take_join", "cg_instant", "cg_call")}
    sdk = {"join": "", "instant": False}
    web.cg_ready = lambda: True
    web.cg_take_join = lambda: sdk.pop("join", "") or ""
    web.cg_instant = lambda: sdk.pop("instant", False)
    web.cg_call = lambda code: None
    calls = []
    try:
        app = App()

        def run_check():                       # the SDK checks run every 30 frames
            app.frames = 29
            app.crazygames()
        # 1. a new player lands in a match vs bots (the website opens on the main menu)
        app.screen = MainMenu(app)
        run_check()
        if not isinstance(app.screen, Game) or app.screen.mode != "local":
            problems.add("first launch did not start a match (screen=%s)" % type(app.screen).__name__)
        # 2. a friend's invite while playing: leave the match, open JOIN with their code
        sdk["join"] = "48213"
        app.start_game = lambda *a, **k: calls.append((a, k))     # don't really connect
        run_check()
        if not isinstance(app.screen, JoinScreen) or app.screen.code.value != "48213":
            problems.add("invite did not open the join screen with the code (screen=%s)" % type(app.screen).__name__)
        elif app.screen.target != "48213":
            problems.add("invite did not start joining room 48213")
        # 3. "play with friends" from the menu: host an online room right away
        app.screen = MainMenu(app)
        sdk["instant"] = True
        run_check()
        if not any(k.get("online") for a, k in calls):
            problems.add("instant multiplayer did not host an online room")
    finally:
        for k, v in saved.items():
            setattr(web, k, v)


if __name__ == "__main__":
    for m in MAPS:
        for rules in ("br", "tdm"):
            full_local_match(m["id"], rules)()
    pause_and_spectate()
    progression()
    crazygames_flow()
    lan_everyone()
    if "--online" in sys.argv:
        online_room()
    failed = [r for r in results if r[1]]
    print("\n%d / %d scenarios passed" % (len(results) - len(failed), len(results)))
    sys.exit(1 if failed else 0)
