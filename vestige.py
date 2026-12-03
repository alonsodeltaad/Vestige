#!/usr/bin/env python3
"""
VESTIGE — Digital footprint reconnaissance.

A thin, fast orchestrator that runs several open-source OSINT tools at once,
from different angles, against YOUR OWN identifiers, then merges everything into
one clean report.

Angles covered:
  - Account existence by email ............ holehe, mailaccess
  - Email / username availability ......... socialscan
  - Breaches & leaked credentials ......... h8mail, mailaccess
  - Username enumeration across sites ..... maigret, sherlock
  - Domain reconnaissance ................. theHarvester

Usage:
  vestige.py scan -e you@example.com -u your_user -d your-domain.com
  vestige.py check                 # which tools are installed
  vestige.py install               # install missing tools (pipx)
  vestige.py report [DIR]          # merge logs of a run into report.txt

Use only on addresses, usernames and domains you own or are authorized to test.
"""

import argparse
import math
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

RUN_PREFIX = "vestige_"

# API keys VESTIGE passes through to the tools (env vars they already read).
KNOWN_KEYS = ["GITHUB_TOKEN", "HIBP_API_KEY", "BREACHDIRECTORY_API_KEY"]


def load_dotenv():
    """Load KEY=VALUE pairs from .env into the environment (without printing them).

    Looks in ./.env and ~/.config/vestige/.env. Values already set in the real
    environment win, so an exported var is never overwritten. Lines may start
    with `export` and values may be quoted. Returns the names found (not values).
    """
    candidates = [Path(".env"), Path.home() / ".config" / "vestige" / ".env"]
    loaded = []
    for path in candidates:
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.lower().startswith("export "):
                line = line[7:]
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
                loaded.append(key)
    return loaded


# ---------------------------------------------------------------------------
# Terminal colors (auto-disabled when not a TTY or when NO_COLOR is set).
# ---------------------------------------------------------------------------
class C:
    enabled = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None

    RESET = "\x1b[0m"
    BOLD = "\x1b[1m"
    DIM = "\x1b[2m"
    RED = "\x1b[31m"
    GREEN = "\x1b[32m"
    YELLOW = "\x1b[33m"
    BLUE = "\x1b[34m"
    MAGENTA = "\x1b[35m"
    CYAN = "\x1b[36m"

    @classmethod
    def paint(cls, code, text):
        return f"{code}{text}{cls.RESET}" if cls.enabled else text


def c(code, text):
    return C.paint(code, text)


# --- Pink / purple gradient (deep purple -> magenta -> light pink)
_PALETTE = [
    (120, 45, 190),   # deep purple
    (165, 55, 220),   # violet
    (210, 70, 215),   # magenta
    (240, 100, 200),  # pink
    (255, 155, 215),  # light pink
]


def _sample(t):
    t %= 1.0
    seg = t * (len(_PALETTE) - 1)
    i = int(seg)
    f = seg - i
    r1, g1, b1 = _PALETTE[i]
    r2, g2, b2 = _PALETTE[min(i + 1, len(_PALETTE) - 1)]
    return (int(r1 + (r2 - r1) * f),
            int(g1 + (g2 - g1) * f),
            int(b1 + (b2 - b1) * f))


def _grad(text, phase=0.0, spread=1.0):
    """Color a line with a flowing truecolor gradient (plain if colors off)."""
    if not C.enabled:
        return text
    chars = list(text)
    width = max(1, len(chars) - 1)
    out = []
    for i, ch in enumerate(chars):
        if ch == " ":
            out.append(" ")
            continue
        r, g, b = _sample(phase + spread * (i / width))
        out.append(f"\x1b[38;2;{r};{g};{b}m{ch}")
    out.append(C.RESET)
    return "".join(out)


# --- The all-seeing winged eye, drawn as a filled Braille image (2x4 dots/char).
_EYE_PW, _EYE_PH = 150, 80
_DOT = [[0x01, 0x08], [0x02, 0x10], [0x04, 0x20], [0x40, 0x80]]


def _build_eye_grid():
    """Rasterize the winged eye into a pixel grid; return (grid, cx, cy)."""
    PW, PH = _EYE_PW, _EYE_PH
    CX, CY = PW // 2, PH // 2
    grid = [[0] * PW for _ in range(PH)]

    def dot(x, y):
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < PW and 0 <= yi < PH:
            grid[yi][xi] = 1

    def stamp(x, y, r):
        r = max(0.6, r)
        for yy in range(int(y - r), int(y + r) + 1):
            for xx in range(int(x - r), int(x + r) + 1):
                if (xx - x) ** 2 + (yy - y) ** 2 <= r * r:
                    dot(xx, yy)

    def stroke(x0, y0, ang, length, curve=0.0, r0=1.5, r1=0.8):
        steps = max(2, int(length * 1.2))
        for i in range(steps + 1):
            t = i / steps
            d = t * length
            stamp(x0 + math.cos(ang) * d, y0 + math.sin(ang) * d + curve * d * t,
                  r0 + (r1 - r0) * t)

    ew, eh = 18, 10
    ox, oy = CX + ew + 2, CY - 1
    stroke(ox - 2, oy - 2, math.radians(-24), 46, curve=0.012, r0=1.8, r1=0.7)
    for deg, length in [(-20, 44), (-10, 52), (-1, 56), (8, 54),
                        (17, 48), (26, 40), (34, 31)]:
        stroke(ox, oy, math.radians(deg), length, curve=0.016, r0=1.5, r1=0.45)

    # mirror right half -> left half (perfect symmetry, centered eye)
    for y in range(PH):
        for x in range(CX):
            grid[y][x] = grid[y][min(PW - 1, 2 * CX - x)]

    # clear a clean window, then draw the eye on top
    for y in range(PH):
        for x in range(PW):
            if ((x - CX) / (ew + 5.0)) ** 2 + ((y - CY) / (eh + 4.0)) ** 2 <= 1.0:
                grid[y][x] = 0
    for a in range(0, 360, 2):
        ang = math.radians(a)
        stamp(CX + ew * math.cos(ang), CY + eh * math.sin(ang), 1.2)
    for a in range(0, 360, 3):
        ang = math.radians(a)
        stamp(CX + 7.5 * math.cos(ang), CY + 7.5 * math.sin(ang), 1.0)
    stamp(CX, CY, 2.6)
    return grid, CX, CY


def _winged_eye():
    """Braille rows of the winged eye, each cell colored radially (pink center)."""
    grid, CX, CY = _build_eye_grid()
    PW, PH = _EYE_PW, _EYE_PH
    maxd = (CX ** 2 + CY ** 2) ** 0.5

    cell_rows = []
    for cy in range(0, PH, 4):
        cells = []
        for cx in range(0, PW, 2):
            bits = 0
            for dy in range(4):
                for dx in range(2):
                    yy, xx = cy + dy, cx + dx
                    if 0 <= yy < PH and 0 <= xx < PW and grid[yy][xx]:
                        bits |= _DOT[dy][dx]
            cells.append(bits)
        cell_rows.append((cy, cells))

    blank = lambda r: all(b == 0 for b in r[1])
    while cell_rows and blank(cell_rows[0]):
        cell_rows.pop(0)
    while cell_rows and blank(cell_rows[-1]):
        cell_rows.pop()

    lines = []
    for cy, cells in cell_rows:
        last = max((i for i, b in enumerate(cells) if b), default=-1)
        parts = []
        for cx, bits in enumerate(cells[:last + 1]):
            ch = chr(0x2800 + bits)
            if bits == 0 or not C.enabled:
                parts.append(ch)
                continue
            x, y = cx * 2 + 1, cy + 2
            d = (((x - CX) ** 2 + ((y - CY) * 1.6) ** 2) ** 0.5) / maxd
            r, g, b = _sample(max(0.0, 1.0 - d))  # center -> light pink
            parts.append(f"\x1b[38;2;{r};{g};{b}m{ch}")
        if C.enabled:
            parts.append(C.RESET)
        lines.append("".join(parts))
    return lines


WORDMARK = r"""
 ██╗   ██╗███████╗███████╗████████╗██╗ ██████╗ ███████╗
 ██║   ██║██╔════╝██╔════╝╚══██╔══╝██║██╔════╝ ██╔════╝
 ██║   ██║█████╗  ███████╗   ██║   ██║██║  ███╗█████╗
 ╚██╗ ██╔╝██╔══╝  ╚════██║   ██║   ██║██║   ██║██╔══╝
  ╚████╔╝ ███████╗███████║   ██║   ██║╚██████╔╝███████╗
   ╚═══╝  ╚══════╝╚══════╝   ╚═╝   ╚═╝ ╚═════╝ ╚══════╝
"""

TAGLINE = "Digital footprint reconnaissance  ·  the all-seeing eye"


def banner():
    for row in _winged_eye():
        print("  " + row)
    for i, row in enumerate(WORDMARK.strip("\n").splitlines()):
        print(_grad(row, phase=0.08 + 0.1 * i, spread=0.8))
    print("  " + c(C.DIM, TAGLINE))
    print("  " + c(C.YELLOW, "Use only on your own assets or with authorization.") + "\n")


# ---------------------------------------------------------------------------
# Tool registry.
#   bin   : executable looked up on PATH (and installed via pipx)
#   pkg   : PyPI package name for `pipx install`
#   needs : inputs consumed (email / username / domain / email_or_username)
#   build : (email, username, domain, outdir) -> command list
# Adding a tool = one entry here; it is picked up by scan/check/install.
# ---------------------------------------------------------------------------
TOOLS = [
    {
        "name": "mailaccess", "bin": "mailaccess", "pkg": "mailaccess",
        "needs": ["email"],
        "build": lambda e, u, d, o: ["mailaccess", "investigate", e, "-m", "all"],
    },
    {
        "name": "holehe", "bin": "holehe", "pkg": "holehe",
        "needs": ["email"],
        "build": lambda e, u, d, o: ["holehe", e],
    },
    {
        "name": "h8mail", "bin": "h8mail", "pkg": "h8mail",
        "needs": ["email"],
        "build": lambda e, u, d, o: ["h8mail", "-t", e],
    },
    {
        "name": "socialscan", "bin": "socialscan", "pkg": "socialscan",
        "needs": ["email_or_username"],
        "build": lambda e, u, d, o: ["socialscan", *[x for x in (e, u) if x]],
    },
    {
        "name": "maigret", "bin": "maigret", "pkg": "maigret",
        "needs": ["username"],
        "build": lambda e, u, d, o: ["maigret", u, "--folderoutput", str(o / "maigret")],
    },
    {
        "name": "sherlock", "bin": "sherlock", "pkg": "sherlock-project",
        "needs": ["username"],
        "build": lambda e, u, d, o: ["sherlock", u, "--folderoutput", str(o / "sherlock")],
    },
    {
        "name": "theHarvester", "bin": "theHarvester", "pkg": "theHarvester",
        "needs": ["domain"],
        "build": lambda e, u, d, o: ["theHarvester", "-d", d, "-b", "all"],
    },
]


def tool_applies(tool, email, username, domain):
    for need in tool["needs"]:
        if need == "email" and email:
            return True
        if need == "username" and username:
            return True
        if need == "domain" and domain:
            return True
        if need == "email_or_username" and (email or username):
            return True
    return False


def is_installed(tool):
    return shutil.which(tool["bin"]) is not None


# ---------------------------------------------------------------------------
# Log cleaning for the merged report.
# ---------------------------------------------------------------------------
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\[[0-9;]+m")

# Lines matching any of these are dropped as noise.
NOISE_PATTERNS = [
    re.compile(r"(?i)syntaxwarning"),
    re.compile(r"(?i)deprecationwarning"),
    re.compile(r"warnings?\.warn"),
    re.compile(r"(?i)official .*posts"),
    re.compile(r"(?i)use responsibly"),
    re.compile(r"(?i)^\s*version \d"),
    re.compile(r"(?i)heartfelt email osint"),
    re.compile(r"(?i)read the docs"),
    re.compile(r"khast3x"),
]

# Characters typical of ASCII-art banners / box drawing.
ART_CHARS = set("|_.-=;!*/\\()[]{}~^<>█╗╚╔╝║═╬╣╠╦╩▀▄°·•▓▒░ ")

# Lines that are actual findings, surfaced into KEY FINDINGS.
HIGHLIGHT_PATTERNS = [
    re.compile(r"\[\+\]"),                               # holehe: found account
    re.compile(r"(?i)\bfound\b"),
    re.compile(r"(?i)\bbreach"),
    re.compile(r"(?i)already in use|is taken|unavailable|registered"),
]


def strip_ansi(text):
    return ANSI_RE.sub("", text)


def is_art_line(line):
    s = line.strip()
    if len(s) < 8:
        return False
    non_space = [ch for ch in s if not ch.isspace()]
    if not non_space:
        return False
    art = sum(1 for ch in non_space if ch in ART_CHARS)
    return art / len(non_space) >= 0.7


def clean_text(text):
    """Strip colors, drop banners/warnings/promo lines, collapse blank runs."""
    out = []
    blanks = 0
    for raw in strip_ansi(text).splitlines():
        line = raw.rstrip()
        if any(p.search(line) for p in NOISE_PATTERNS):
            continue
        if is_art_line(line):
            continue
        if not line.strip():
            blanks += 1
            if blanks > 1:
                continue
            out.append("")
            continue
        blanks = 0
        out.append(line)
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


def extract_highlights(tool, cleaned):
    hits = []
    for line in cleaned.splitlines():
        s = line.strip()
        if not s:
            continue
        if any(p.search(s) for p in HIGHLIGHT_PATTERNS):
            hits.append((tool, s))
    return hits


# ---------------------------------------------------------------------------
# Commands.
# ---------------------------------------------------------------------------
def cmd_check():
    print(c(C.BOLD, "Tool status:") + "\n")
    missing = []
    for tool in TOOLS:
        if is_installed(tool):
            mark = c(C.GREEN, "  ok   ")
            print(f"{mark} {tool['name']:<14} {c(C.DIM, shutil.which(tool['bin']))}")
        else:
            mark = c(C.RED, " miss  ")
            print(f"{mark} {tool['name']:<14} {c(C.DIM, 'pipx install ' + tool['pkg'])}")
            missing.append(tool)
    print()
    if missing:
        print(c(C.YELLOW, f"{len(missing)} missing. Run: ") + c(C.BOLD, "vestige.py install"))
    else:
        print(c(C.GREEN, "All tools installed."))
    return missing


def cmd_install():
    if shutil.which("pipx") is None:
        print(c(C.RED, "pipx not found.") + " Install it first:")
        print("  sudo pacman -S python-pipx      (Arch)")
        print("  python -m pip install --user pipx")
        sys.exit(1)

    missing = [t for t in TOOLS if not is_installed(t)]
    if not missing:
        print(c(C.GREEN, "Nothing to install — all tools present."))
        return

    print(c(C.BOLD, f"Installing {len(missing)} tool(s) via pipx...") + "\n")
    failed = []
    for tool in missing:
        print(c(C.CYAN, f"pipx install {tool['pkg']}"))
        proc = subprocess.run(["pipx", "install", tool["pkg"]], check=False)
        if proc.returncode != 0 or not is_installed(tool):
            failed.append(tool["name"])

    print()
    if failed:
        print(c(C.RED, "Failed: ") + ", ".join(failed))
        print(c(C.DIM, "Check pipx output — the PyPI package name may differ."))
        sys.exit(1)
    print(c(C.GREEN, "Installation complete."))


def run_tool(name, cmd, outdir, timeout):
    """Run one tool, capturing stdout+stderr into <name>.log."""
    log_path = outdir / f"{name}.log"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            proc = subprocess.run(
                cmd, stdout=log, stderr=subprocess.STDOUT,
                timeout=(timeout or None), check=False,
            )
    except subprocess.TimeoutExpired:
        return name, "timeout"
    except Exception as exc:  # noqa: BLE001
        return name, f"error ({exc})"
    return name, "ok" if proc.returncode == 0 else f"error (exit {proc.returncode})"


def status_color(status):
    if status == "ok":
        return c(C.GREEN, status)
    if status == "timeout":
        return c(C.YELLOW, status)
    return c(C.RED, status)


def cmd_scan(args):
    outdir = Path(f"{RUN_PREFIX}{datetime.now():%Y%m%d_%H%M%S}")
    outdir.mkdir(parents=True, exist_ok=True)
    # remember the targets so `report` can classify them later
    (outdir / "targets.txt").write_text(
        f"email: {args.email or ''}\n"
        f"username: {args.username or ''}\n"
        f"domain: {args.domain or ''}\n",
        encoding="utf-8")

    tasks, missing = [], []
    for tool in TOOLS:
        if not tool_applies(tool, args.email, args.username, args.domain):
            continue
        if not is_installed(tool):
            missing.append(tool["name"])
            continue
        tasks.append((tool["name"],
                      tool["build"](args.email, args.username, args.domain, outdir)))

    print(c(C.BOLD, "Targets:"))
    print(f"  email    {args.email or c(C.DIM, '—')}")
    print(f"  username {args.username or c(C.DIM, '—')}")
    print(f"  domain   {args.domain or c(C.DIM, '—')}")
    print(f"  output   {c(C.CYAN, str(outdir))}")
    active_keys = [k for k in KNOWN_KEYS if os.environ.get(k)]
    if active_keys:
        print(f"  api keys {c(C.GREEN, ', '.join(active_keys))}")
    else:
        print(f"  api keys {c(C.DIM, 'none (see .env.example)')}")
    if missing:
        print(c(C.YELLOW, "  missing  ") + ", ".join(missing)
              + c(C.DIM, "  (run: vestige.py install)"))
    print()

    if not tasks:
        print(c(C.YELLOW, "Nothing to run."))
        return outdir

    print(c(C.BOLD, f"Running {len(tasks)} tool(s) in parallel...") + "\n")
    workers = args.jobs if args.jobs > 0 else len(tasks)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_tool, n, cmd, outdir, args.timeout): n
                   for n, cmd in tasks}
        for future in as_completed(futures):
            name, status = future.result()
            print(f"  {c(C.DIM, '•')} {name:<14} {status_color(status)}")

    print("\n" + c(C.GREEN, "Done. ") + f"Logs in {c(C.CYAN, str(outdir))}")
    return outdir


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_COL = {"g": C.GREEN, "r": C.RED, "y": C.YELLOW, "c": C.CYAN, "d": C.DIM, "none": None}


def _read_targets(folder):
    out = {"email": None, "username": None, "domain": None}
    meta = folder / "targets.txt"
    if meta.is_file():
        for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
            k, _, v = line.partition(":")
            k, v = k.strip().lower(), v.strip()
            if k in out and v:
                out[k] = v
    return out


def _infer_email(raws):
    for tool in ("holehe", "mailaccess", "h8mail"):
        m = _EMAIL_RE.search(raws.get(tool, ""))
        if m:
            return m.group(0)
    return None


def _norm(name):
    """Canonical key so 'Office365' and 'office365.com' collapse to one account."""
    s = re.sub(r"\.(com|org|net|io|co|me|ru|fr|ch|eu|tv|fm|so|to|us|uk|es)\b.*$", "",
               name.strip().lower())
    return re.sub(r"[^a-z0-9]", "", s)


def _wrap(items, width=76, sep=", "):
    lines, cur = [], ""
    for it in items:
        piece = (sep if cur else "") + it
        if cur and len(cur) + len(piece) > width:
            lines.append(cur)
            cur = it
        else:
            cur += piece
    if cur:
        lines.append(cur)
    return lines


def consolidate(folder, raws):
    """Merge all tools into one ordered, deduplicated set of findings (rows)."""
    t = _read_targets(folder)
    email = t["email"] or _infer_email(raws)
    ma, ho, h8 = (raws.get("mailaccess", ""), raws.get("holehe", ""),
                  raws.get("h8mail", ""))

    # --- confirmed accounts (norm -> display; prefer the domain form) ---
    confirmed = {}

    def add_conf(display):
        k = _norm(display)
        if k and ("." in display or k not in confirmed):
            confirmed.setdefault(k, display)
            if "." in display:
                confirmed[k] = display

    for m in re.finditer(r"\[\+\]\s+([a-z0-9.-]+\.[a-z]{2,})", ho, re.I):
        add_conf(m.group(1).lower())
    for m in re.finditer(r"[✓✔]\s*([A-Za-z0-9 ._-]+?)\s+account found", ma):
        add_conf(m.group(1).strip())

    # --- possible / low-confidence accounts ---
    possible = {}

    def add_poss(display):
        k = _norm(display)
        if k and k not in confirmed and k not in possible:
            possible[k] = display

    for m in re.finditer(r"~\s+([A-Za-z0-9 ._-]+?)\s+email registration signal", ma):
        add_poss(m.group(1).strip())
    for m in re.finditer(r"~\s+([A-Za-z0-9 ._-]+?)\s{2,}(?:https?://)?[\w.-]+/\S+", ma):
        add_poss(m.group(1).strip())

    # username profiles from maigret/sherlock go straight to confirmed
    for tool in ("maigret", "sherlock"):
        for m in re.finditer(r"\[\+\]\s+([A-Za-z0-9 .()&_-]+?):\s*https?://",
                             raws.get(tool, "")):
            add_conf(m.group(1).strip())

    # --- build the ordered rows ---
    rows = []

    identity = []
    if email:
        mx = re.search(r"MX:\s*(.+)", ma)
        dom = email.split("@")[-1]
        identity.append(("Email provider",
                         dom + (f" ({mx.group(1).strip()})" if mx else "")))
    g = re.search(r"google_account\s+(\S+)", ma)
    if g:
        identity.append(("Google account", g.group(1)))
    if identity:
        rows.append(("head", "IDENTITY"))
        for label, val in identity:
            rows.append(("kv", label, val, "c"))

    rows.append(("head", f"CONFIRMED ACCOUNTS ({len(confirmed)})"))
    if confirmed:
        for ln in _wrap(sorted(confirmed.values(), key=str.lower)):
            rows.append(("line", ln, "g"))
    else:
        rows.append(("line", "none detected", "d"))

    if possible:
        rows.append(("head", f"POSSIBLE / LOW CONFIDENCE ({len(possible)})"))
        for ln in _wrap(sorted(possible.values(), key=str.lower)):
            rows.append(("line", ln, "y"))

    # --- exposure / breaches ---
    rows.append(("head", "EXPOSURE"))
    expo = re.search(r"Exposure:\s*(\d+)/100", ma)
    risk = re.search(r"Risk:\s*(LOW|MEDIUM|HIGH)", ma) or \
        re.search(r"Cred Risk:\s*\d+\s*(LOW|MEDIUM|HIGH)", ma)
    br = re.search(r"Breaches:\s*(\d+)\s*\|\s*Pastes:\s*(\d+)\s*\|\s*Stealer:\s*(\d+)", ma)
    h8s = re.search(r"\b(Not Compromised|Compromised)\b", h8)
    risk_kind = {"LOW": "g", "MEDIUM": "y", "HIGH": "r"}.get(
        risk.group(1) if risk else "", "none")
    if expo:
        label = f"{expo.group(1)}/100" + (f"  ({risk.group(1)})" if risk else "")
        rows.append(("kv", "Exposure score", label, risk_kind))
    if br:
        b, p, s = br.groups()
        kind = "r" if any(int(x) for x in (b, p, s)) else "g"
        rows.append(("kv", "Breaches", f"{b}  ·  pastes {p}  ·  stealer logs {s}", kind))
    if h8s:
        rows.append(("kv", "h8mail", h8s.group(1),
                     "g" if h8s.group(1) == "Not Compromised" else "r"))
    if not (expo or br or h8s):
        rows.append(("line", "no exposure data", "d"))

    # --- domain target ---
    if t["domain"]:
        harv = raws.get("theHarvester", "")
        emails = len(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", harv)))
        hosts = len(set(re.findall(r"\b[a-z0-9-]+\.[a-z0-9.-]+\.[a-z]{2,}\b", harv, re.I)))
        rows.append(("head", f"DOMAIN {t['domain']}"))
        rows.append(("kv", "Emails found", str(emails), "g" if emails else "d"))
        rows.append(("kv", "Hosts/subdomains", str(hosts), "g" if hosts else "d"))

    # --- notes ---
    skipped = re.search(r"(\d+)\s+modules skipped", ma)
    if skipped:
        rows.append(("head", "NOTES"))
        rows.append(("line", f"{skipped.group(1)} modules skipped — add API keys "
                     "(HIBP, Hunter, Shodan) for deeper coverage.", "d"))

    return email, rows


def _render_plain(rows):
    out = []
    for seg in rows:
        if seg[0] == "head":
            out += ["", seg[1], "-" * len(seg[1])]
        elif seg[0] == "kv":
            out.append(f"  {seg[1]:<17} {seg[2]}")
        elif seg[0] == "line":
            out.append("  " + seg[1])
    return out


def _render_term(email, rows):
    print("\n" + c(C.BOLD + C.MAGENTA, f"VESTIGE  ·  {email or 'report'}"))
    print(c(C.DIM, "green = confirmed · yellow = possible · red = risk"))
    for seg in rows:
        if seg[0] == "head":
            print("\n" + c(C.BOLD, seg[1]))
        elif seg[0] == "kv":
            col = _COL.get(seg[3])
            val = c(col, seg[2]) if col else seg[2]
            print("  " + c(C.DIM, f"{seg[1]:<17}") + " " + val)
        elif seg[0] == "line":
            col = _COL.get(seg[2])
            print("  " + (c(col, seg[1]) if col else seg[1]))


def cmd_report(target):
    target = Path(target)
    if not target.is_dir():
        print(c(C.RED, f"No such folder: {target}"))
        return None

    logs = sorted(target.glob("*.log"))
    if not logs:
        print(c(C.YELLOW, f"No .log files in {target}"))
        return None

    raws = {log.stem: strip_ansi(log.read_text(encoding="utf-8", errors="replace"))
            for log in logs}
    email, rows = consolidate(target, raws)

    report_path = target / "report.txt"
    width = 74
    with report_path.open("w", encoding="utf-8") as rep:
        rep.write("=" * width + "\n")
        rep.write(f"  VESTIGE REPORT  ·  {email or target.name}\n")
        rep.write(f"  Generated: {datetime.now():%Y-%m-%d %H:%M:%S}\n")
        rep.write("  Only important findings, merged from all tools.\n")
        rep.write("=" * width + "\n")
        for line in _render_plain(rows):
            rep.write(line + "\n")

    print(c(C.GREEN, "report.txt created: ") + c(C.CYAN, str(report_path)))
    _render_term(email, rows)
    return report_path


def cmd_demo():
    """Print a sample consolidated report with placeholder data (no tools run)."""
    email = "you@example.com"
    rows = [
        ("head", "IDENTITY"),
        ("kv", "Email provider", "example.com (Demo Mail)", "c"),
        ("kv", "Google account", "demo_user", "c"),
        ("head", "CONFIRMED ACCOUNTS (4)"),
        ("line", "github.com, Patreon, reddit.com, spotify.com", "g"),
        ("head", "POSSIBLE / LOW CONFIDENCE (6)"),
        ("line", "Adobe, Canva, Duolingo, Pinterest, SpaceHey, Wix", "y"),
        ("head", "EXPOSURE"),
        ("kv", "Exposure score", "42/100  (MEDIUM)", "y"),
        ("kv", "Breaches", "1  ·  pastes 0  ·  stealer logs 0", "r"),
        ("kv", "h8mail", "Not Compromised", "g"),
        ("head", "NOTES"),
        ("line", "demo output — sample data, no tools were run.", "d"),
    ]
    _render_term(email, rows)


def latest_run_dir():
    runs = sorted(
        list(Path(".").glob(f"{RUN_PREFIX}*")) + list(Path(".").glob("footprint_*")),
        key=lambda p: p.stat().st_mtime,
    )
    return runs[-1] if runs else None


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------
def build_parser():
    parser = argparse.ArgumentParser(
        prog="vestige.py",
        description="VESTIGE — run OSINT tools together over your own identifiers.",
    )
    parser.add_argument("--no-color", action="store_true", help="disable colored output")
    sub = parser.add_subparsers(dest="command")

    p_scan = sub.add_parser("scan", help="run the tools over your identifiers")
    p_scan.add_argument("-e", "--email", help="your email address")
    p_scan.add_argument("-u", "--username", help="your username")
    p_scan.add_argument("-d", "--domain", help="a domain you own")
    p_scan.add_argument("-j", "--jobs", type=int, default=0,
                        help="max tools in parallel (0 = all at once)")
    p_scan.add_argument("-t", "--timeout", type=int, default=0,
                        help="per-tool timeout in seconds (0 = none)")
    p_scan.add_argument("-r", "--report", action="store_true",
                        help="(deprecated: the report is always built now)")

    sub.add_parser("check", help="show which tools are installed")
    sub.add_parser("install", help="install missing tools via pipx")
    sub.add_parser("demo", help="show a sample report (placeholder data, no tools run)")

    p_report = sub.add_parser("report", help="merge a run's logs into report.txt")
    p_report.add_argument("dir", nargs="?", help="run folder (default: latest)")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if getattr(args, "no_color", False):
        C.enabled = False

    load_dotenv()  # make .env keys available to the child tools

    if args.command == "check":
        banner()
        cmd_check()
    elif args.command == "install":
        banner()
        cmd_install()
    elif args.command == "demo":
        banner()
        cmd_demo()
    elif args.command == "report":
        target = Path(args.dir) if args.dir else latest_run_dir()
        if target is None:
            parser.error(f"no {RUN_PREFIX}* folder found; pass one: report DIR")
        cmd_report(target)
    elif args.command == "scan":
        if not (args.email or args.username or args.domain):
            parser.error("pass at least one of -e (email), -u (username), -d (domain)")
        banner()
        outdir = cmd_scan(args)
        # always build + print the consolidated report when there is output
        if outdir is not None and any(outdir.glob("*.log")):
            print()
            cmd_report(outdir)
    else:
        banner()
        parser.print_help()


if __name__ == "__main__":
    main()
