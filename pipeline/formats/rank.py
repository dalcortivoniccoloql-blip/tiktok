"""Format RANK THEM (slot "data" delle 12 UTC, 2026-12-19).

Ogni video ha 3 round. In ogni round compaiono 4 paesi della stessa regione
(lettere A-D) e chi guarda li mette in ordine per popolazione o per superficie.
Poi un countdown e la classifica si rivela con barre che crescono e i valori.
Il ciclo e' lo stesso del quiz (domanda, countdown, rivelazione), che sul canale
fa ~1.000 view a video contro le ~3 degli absurd facts (yt-dlp, 19/12/2026).

Regole di qualita' (per non prendere commenti "sbagliato"):
  - tra due posizioni vicine almeno +15% (popolazione) / +12% (superficie):
    sotto quella soglia le fonti non sono d'accordo tra loro
  - mai un paese che torna prima di NO_REPEAT_VIDEOS video
  - nel 3o round la classifica chiesta NON coincide con quella dell'altra metrica
    (il paese piu' grande non e' il piu' popoloso): e' il round "trappola"

Tutto viene dai dati gia' versionati del quiz (countries.json + assets/flags).
    py pipeline/formats/rank.py build            # (ri)genera pipeline/queues/rank.json
    py pipeline/formats/rank.py render 1 2 3     # render di prova in output/rank/
"""
from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PIPE))

from config import WIDTH, HEIGHT, FPS, AUDIO_DIR, OUTPUT_DIR  # noqa: E402
from formats import quiz as Q  # noqa: E402

QUEUE_P = PIPE / "queues" / "rank.json"

SEED             = 20261219
COUNTDOWN_S      = 4.0          # 4 paesi da ordinare: serve un secondo in piu' del quiz
NO_REPEAT_VIDEOS = 8
MIN_GAP          = {"population": 1.15, "area": 1.12}
MAX_GAP          = 6.0          # oltre, l'ordine e' ovvio (Cina contro Bhutan)
GROW_S           = 0.8          # durata della crescita delle barre alla rivelazione

REGION_PHRASE = {"Europe": "European countries", "Asia": "Asian countries",
                 "Africa": "African countries", "Americas": "countries in the Americas",
                 "Oceania": "Pacific countries"}
METRIC_LABEL  = {"population": "MOST PEOPLE FIRST", "area": "BIGGEST FIRST"}
METRIC_WORD   = {"population": "population", "area": "size"}

GRAD   = ((147, 51, 234), (24, 10, 52))
GOLD   = (253, 224, 71)
MEDAL  = [(250, 204, 21), (203, 213, 225), (217, 119, 6), (71, 85, 105)]
WHITE, INK, GREEN = Q.WHITE, Q.INK, Q.GREEN

TITLE_TEMPLATES = [
    "Rank {a}, {b}, {c} and {d} by {m}",
    "Can you rank these {region} by {m}?",
    "{a} or {b}: which has more {mm}?",
    "Most people get this ranking wrong",
    "Put {a}, {b}, {c} and {d} in order",
]
TITLE_MAX = 100 - len(" #Shorts")


# ── coda ───────────────────────────────────────────────────────────────────────

def _ordered(cs4, metric):
    return sorted(cs4, key=lambda c: -c["area_km2" if metric == "area" else "population"])


def _val(c, metric):
    return c["area_km2"] if metric == "area" else c["population"]


def _ok(cs4, metric, trap):
    o = _ordered(cs4, metric)
    for a, b in zip(o, o[1:]):
        r = _val(a, metric) / _val(b, metric)
        if not MIN_GAP[metric] <= r <= MAX_GAP:
            return False
    if trap:
        other = "area" if metric == "population" else "population"
        o2 = _ordered(cs4, other)
        if o2[0] is o[0] or sum(x is not y for x, y in zip(o, o2)) < 3:
            return False
    return True


def _round(rng, cs, i, metric, used, region):
    max_tier = [1, 1, 2][i]
    pool = [c for c in cs if c["region"] == region and c["tier"] <= max_tier
            and c["area_km2"] and c["cca2"] not in used]
    if len(pool) < 4:
        return None
    for _ in range(3000):
        four = rng.sample(pool, 4)
        if i > 0 and not any(c["tier"] >= i for c in four):
            continue                        # i round 2-3 devono avere almeno un paese meno noto
        rk = [four.index(c) for c in _ordered(four, metric)]
        if rk in ([0, 1, 2, 3], [3, 2, 1, 0]):
            continue                        # risposta "ABCD" o "DCBA": sembra un errore
        if _ok(four, metric, trap=(i == 2)):
            break
    else:
        return None
    order = _ordered(four, metric)
    ranking = [four.index(c) for c in order]          # indici (lettere) dal primo all'ultimo
    names = [c["name"] for c in four]
    # voce corta (il primo render durava 44 s): metrica e valori sono gia' a schermo
    by = "Most people first." if metric == "population" else "Biggest first."
    say_q = {0: f"Rank them! {by}", 1: f"Now by {METRIC_WORD[metric]}. {by}",
             2: f"Last one, it's a trap! {by}"}[i]
    ns = [Q.the(c["name"]) for c in order]
    say_a = Q._cap(f"{ns[0]}, {ns[1]}, {ns[2]}, {ns[3]}!")
    return {"metric": metric, "region": region, "show": [c["cca2"] for c in four], "names": names,
            "values": [round(_val(c, metric)) for c in four], "ranking": ranking,
            "say_q": say_q, "say_a": say_a}


def build_queue(n_videos: int = 120) -> list[dict]:
    rng = random.Random(SEED)
    rng_t = random.Random(SEED + 1)
    cs = Q.load_countries()
    regions = ["Europe", "Asia", "Africa", "Americas"]
    recent: list[list[str]] = []
    queue, taken = [], set()
    for k in range(n_videos):
        used = {c for v in recent[-NO_REPEAT_VIDEOS:] for c in v}
        metrics = ["population", "area", "population"] if k % 2 == 0 else ["area", "population", "area"]
        regs = regions[k % 4:] + regions[:k % 4]
        rounds, this = [], []
        for i, metric in enumerate(metrics):
            r = None
            for reg in regs[i:] + regs[:i]:
                r = _round(rng, cs, i, metric, used | set(this), reg)
                if r:
                    break
            if r is None:
                raise RuntimeError(f"rank {k + 1}: nessun round {i} valido")
            rounds.append(r)
            this += r["show"]
        recent.append(this)
        item = {"format": "rank", "kind": "rank", "id": k + 1, "rounds": rounds}
        item["title"] = _make_title(rng_t, item, k, taken)
        queue.append(item)
    _validate(queue)
    return queue


def _make_title(rng, item, k, taken):
    """Titolo dal contenuto del video, senza svelare la risposta."""
    n = len(TITLE_TEMPLATES)
    for j in range(n):
        tpl = TITLE_TEMPLATES[(k + j) % n]
        for ri in (0, 1, 2):
            r = item["rounds"][ri]
            names = [Q.the(x) for x in r["names"]]
            a, b, c, d = names
            if "{mm}" in tpl:
                if r["metric"] != "population":
                    continue
                a, b = rng.sample(names, 2)
            t = Q._cap(tpl.format(a=a, b=b, c=c, d=d, m=METRIC_WORD[r["metric"]],
                                  mm="people", region=REGION_PHRASE[r["region"]]))
            if len(t) <= TITLE_MAX and t not in taken:
                taken.add(t)
                return t
    raise RuntimeError(f"rank {item['id']}: nessun titolo libero")


def _validate(queue):
    titles = [it["title"] for it in queue]
    assert len(set(titles)) == len(titles), "titoli doppi"
    last_seen: dict[str, int] = {}
    for it in queue:
        codes = [c for r in it["rounds"] for c in r["show"]]
        assert len(set(codes)) == len(codes), f"rank {it['id']}: paese ripetuto nello stesso video"
        for c in codes:
            assert it["id"] - last_seen.get(c, -99) > NO_REPEAT_VIDEOS, f"rank {it['id']}: {c} torna troppo presto"
            last_seen[c] = it["id"]
        for r in it["rounds"]:
            v = sorted(r["values"], reverse=True)
            assert all(a / b >= MIN_GAP[r["metric"]] for a, b in zip(v, v[1:])), f"rank {it['id']}: valori vicini"
            assert [r["values"][i] for i in r["ranking"]] == v, f"rank {it['id']}: ranking incoerente"
            assert r["ranking"] not in ([0, 1, 2, 3], [3, 2, 1, 0]), f"rank {it['id']}: risposta ABCD/DCBA"


def load_queue() -> list[dict]:
    return json.loads(QUEUE_P.read_text(encoding="utf-8")) if QUEUE_P.exists() else []


# ── metadati ───────────────────────────────────────────────────────────────────

def title(item: dict) -> str:
    return item["title"] + " #Shorts"


def description(item: dict) -> str:
    lines = [f"Round {i + 1}: {', '.join(r['names'])} by {METRIC_WORD[r['metric']]}"
             for i, r in enumerate(item["rounds"])]
    return (
        f"{item['title']}. Rank them before the timer runs out!\n\n"
        + "\n".join(lines) + "\n\nComment your order (like CADB) and your score!\n\n"
        "#shorts #quiz #geography #trivia #ranking\n\n"
        "Flags: flagcdn.com (public domain). Country data: mledoze/countries (ODbL), World Bank."
    )


TAGS = ["geography quiz", "rank the countries", "population quiz", "country size",
        "trivia", "quiz shorts", "geography", "countries", "ranking"]


# ── audio e tempi ──────────────────────────────────────────────────────────────

def build_timeline(item: dict, work: Path):
    from moviepy import AudioFileClip
    work.mkdir(parents=True, exist_ok=True)
    lines = [x for r in item["rounds"] for x in (r["say_q"], r["say_a"])] + ["How many did you get right?"]
    paths = Q._tts_lines(lines, work)

    def dur(p):
        a = AudioFileClip(str(p)); d = a.duration; a.close(); return d

    phases, voice, fx_events = [], [], []
    t = 0.0
    for i in range(len(item["rounds"])):
        pq, pa = paths[2 * i], paths[2 * i + 1]
        voice.append((t, pq))
        t_q = t + dur(pq) + 0.1
        phases.append({"q": i, "mode": "ask", "t0": t, "t1": t_q})
        phases.append({"q": i, "mode": "count", "t0": t_q, "t1": t_q + COUNTDOWN_S})
        for s in range(int(COUNTDOWN_S)):
            fx_events.append((t_q + s, Q.TICK))
        t = t_q + COUNTDOWN_S
        fx_events.append((t, Q.DING))
        voice.append((t + 0.15, pa))
        t_end = t + 0.15 + max(dur(pa), GROW_S) + 0.5
        phases.append({"q": i, "mode": "reveal", "t0": t, "t1": t_end})
        t = t_end
    pc = paths[-1]
    voice.append((t, pc))
    t_end = t + dur(pc) + 0.7
    phases.append({"q": len(item["rounds"]) - 1, "mode": "end", "t0": t, "t1": t_end})
    fx = np.zeros(int(Q.SR * (t_end + 1)), dtype=np.float32)
    for st, snd in fx_events:
        a = int(st * Q.SR)
        fx[a:a + len(snd)] += snd[: len(fx) - a]
    return phases, voice, fx, t_end


# ── grafica ────────────────────────────────────────────────────────────────────

def _gradient():
    top, bot = GRAD
    y = np.linspace(0, 1, HEIGHT)[:, None, None]
    arr = np.array(top)[None, None, :] * (1 - y) + np.array(bot)[None, None, :] * y
    return Image.fromarray(np.repeat(arr, WIDTH, axis=1).astype(np.uint8), "RGB")


def fmt_value(v: int, metric: str) -> str:
    if metric == "area":
        return f"{v:,} km²"
    if v >= 1e9:
        return f"{v / 1e9:.2f}B people"
    if v >= 1e6:
        return f"{v / 1e6:.1f}M people" if v < 1e7 else f"{v / 1e6:.0f}M people"
    return f"{v / 1e3:.0f}K people"


def _text_left(d, x, cy, text, size, max_w, fill=WHITE, stroke=5, min_size=30):
    f = Q._font(size)
    while d.textlength(text, font=f) > max_w and size > min_size:
        size -= 2
        f = Q._font(size)
    bb = d.textbbox((0, 0), text, font=f, stroke_width=stroke)
    d.text((x - bb[0], cy - (bb[1] + bb[3]) / 2), text, font=f, fill=fill,
           stroke_width=stroke, stroke_fill=(0, 0, 0))


ROWS_Y = [590, 845, 1100, 1355]
ROW_H  = 232
FOOT_Y = 1625


def _panel(img, cy, alpha):
    """Riquadro riga semitrasparente (ImageDraw su RGBA sostituisce i pixel, non li fonde)."""
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(ov).rounded_rectangle((60, cy - ROW_H / 2 + 10, 1020, cy + ROW_H / 2 - 10), radius=34,
                                         fill=(0, 0, 0, alpha), outline=(0, 0, 0, 255), width=4)
    img.alpha_composite(ov)
    return ImageDraw.Draw(img)


def _header(img, d, item, ri):
    r = item["rounds"][ri]
    Q._text_c(d, WIDTH / 2, 200, "RANK THEM!", 96, stroke=8, max_w=980)
    pill = METRIC_LABEL[r["metric"]]
    f = Q._font(46)
    w = d.textlength(pill, font=f) + 70
    d.rounded_rectangle((WIDTH / 2 - w / 2, 262, WIDTH / 2 + w / 2, 338), radius=38, fill=GOLD,
                        outline=(0, 0, 0), width=4)
    Q._text_c(d, WIDTH / 2, 300, pill, 46, fill=INK, stroke=0)
    for k in range(3):
        cx = WIDTH / 2 + (k - 1) * 70
        box = (cx - 18, 372, cx + 18, 408)
        if k <= ri:
            d.ellipse(box, fill=WHITE, outline=(0, 0, 0), width=3)
        else:
            d.ellipse(box, outline=WHITE, width=5)


def _ask(item, ri):
    r = item["rounds"][ri]
    img = _gradient().convert("RGBA")
    d = ImageDraw.Draw(img)
    _header(img, d, item, ri)
    for k, (code, name) in enumerate(zip(r["show"], r["names"])):
        cy = ROWS_Y[k]
        d = _panel(img, cy, 90)
        d.ellipse((90, cy - 42, 174, cy + 42), fill=WHITE, outline=(0, 0, 0), width=4)
        Q._text_c(d, 132, cy, "ABCD"[k], 50, fill=INK, stroke=0)
        Q._paste_flag(img, code, 320, cy, 240, 160, (WHITE, 5))
        d = ImageDraw.Draw(img)
        Q._text_fit(d, 735, cy, Q.short(name).upper(), 56, 520, 38, stroke=6)
    return img


def _reveal(item, ri, frac, end=False):
    r = item["rounds"][ri]
    img = _gradient().convert("RGBA")
    d = ImageDraw.Draw(img)
    _header(img, d, item, ri)
    top = max(r["values"])
    ease = 1 - (1 - min(max(frac, 0), 1)) ** 3
    for pos, k in enumerate(r["ranking"]):
        cy = ROWS_Y[pos]
        d = _panel(img, cy, 110)
        d.ellipse((84, cy - 44, 172, cy + 44), fill=MEDAL[pos], outline=(0, 0, 0), width=4)
        Q._text_c(d, 128, cy, str(pos + 1), 54, fill=INK if pos < 3 else WHITE, stroke=0)
        Q._paste_flag(img, r["show"][k], 268, cy, 150, 100, (WHITE, 4))
        d = ImageDraw.Draw(img)
        name = f"{'ABCD'[k]}  {Q.short(r['names'][k]).upper()}"
        _text_left(d, 370, cy - 48, name, 48, 620)
        bw = max(24, 610 * r["values"][k] / top) * ease
        d.rounded_rectangle((370, cy + 6, 370 + max(bw, 12), cy + 66), radius=16,
                            fill=GOLD if pos == 0 else (226, 232, 240), outline=(0, 0, 0), width=3)
        if frac >= 1:
            val = fmt_value(r["values"][k], r["metric"])
            vx = 370 + bw + 16
            f = Q._font(40)
            if vx + d.textlength(val, font=f) > 1005:           # non ci sta a destra: dentro la barra
                _text_left(d, 386, cy + 36, val, 40, 600, fill=INK, stroke=0)
            else:
                _text_left(d, vx, cy + 36, val, 40, 1005 - vx, stroke=4)
    order = " ".join("ABCD"[k] for k in r["ranking"])
    if end:
        Q._text_c(d, WIDTH / 2, FOOT_Y, "COMMENT YOUR SCORE!", 70, fill=GOLD, stroke=8, max_w=980)
    else:
        Q._text_c(d, WIDTH / 2, FOOT_Y, f"ANSWER: {order}", 74, fill=GOLD, stroke=8, max_w=980)
    return img


def render(item: dict, out: Path) -> Path:
    import bisect
    from moviepy import AudioArrayClip, AudioFileClip, CompositeAudioClip, VideoClip
    work = AUDIO_DIR / f"rank_{item['id']}"
    phases, voice, fx, total = build_timeline(item, work)
    starts = [p["t0"] for p in phases]
    cache: dict = {}

    def frame(t):
        p = phases[max(bisect.bisect_right(starts, t) - 1, 0)]
        if p["mode"] in ("ask", "count"):
            key = (p["q"], "ask")
            if key not in cache:
                cache.clear()
                cache[key] = _ask(item, p["q"])
            img = cache[key]
            if p["mode"] == "count":
                img = img.copy()
                el = t - p["t0"]
                Q._ring(img, FOOT_Y, max(1, math.ceil(COUNTDOWN_S - el)), 1 - el / COUNTDOWN_S)
            return np.array(img.convert("RGB"))
        frac = 1.0 if p["mode"] == "end" else min((t - p["t0"]) / GROW_S, 1.0)
        key = (p["q"], p["mode"], round(frac, 3) if frac < 1 else 1.0)
        if key not in cache:
            cache.clear()
            cache[key] = _reveal(item, p["q"], frac, end=p["mode"] == "end")
        return np.array(cache[key].convert("RGB"))

    clips = [AudioFileClip(str(p)).with_start(st) for st, p in voice]
    fx_clip = AudioArrayClip(np.stack([fx, fx], axis=1), fps=Q.SR)
    audio = CompositeAudioClip([fx_clip] + clips).with_duration(total)
    out.parent.mkdir(parents=True, exist_ok=True)
    VideoClip(frame, duration=total).with_fps(FPS).with_audio(audio).write_videofile(
        str(out), fps=FPS, codec="libx264", audio_codec="aac", preset="fast",
        ffmpeg_params=["-crf", "23"], logger=None)
    for c in clips:
        c.close()
    print(f"    Rank #{item['id']} -> {out.name}, {total:.1f}s")
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        q = build_queue()
        QUEUE_P.parent.mkdir(parents=True, exist_ok=True)
        QUEUE_P.write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(q)} rank -> {QUEUE_P}")
    elif cmd == "render":
        items = {i["id"]: i for i in load_queue()}
        for n in map(int, sys.argv[2:]):
            render(items[n], OUTPUT_DIR / "rank" / f"rank_{n}.mp4")
    else:
        print(__doc__)
