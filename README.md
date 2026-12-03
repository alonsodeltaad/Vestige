# VESTIGE

> Digital footprint reconnaissance — the all-seeing eye.

VESTIGE is a thin, fast **orchestrator** for open-source OSINT tools. It runs
several of them in parallel against **your own** identifiers (email, username,
domain), from different angles, and merges everything into one clean report.

It does not reinvent any tool — it coordinates the ones you already trust and
removes the busywork of running each by hand and reading seven separate outputs.

```
       ⢀⣀                                                           ⢀⣀
        ⠉⠙⠲⢦⣄⣀                                            ⢀⣀⣤⠶⠚⠉⠁
     ⣀⣀⣀      ⠉⠙⠒⠶⣤⣄⣉⠛⠿⢶⣦⣄⣀      ⣀⣠⣤⣤⣶⣶⣶⣦⣤⣤⣀⡀      ⢀⣀⣤⣶⠾⠟⢋⣁⣤⡴⠖⠚⠉⠁    ⢀⣀⣀⡀
      ⠈⠉⠙⠓⠒⠲⠶⠤⣤⣤⣤⣈⣉⣛⡷⢶⣬⣝⣻⢿⣶⣤⠄ ⣠⣶⠟⠋⠉⢡⡴⠞⠛⠛⠶⣤⠉⠛⢷⣦⡀ ⢤⣴⣾⢿⣛⣭⣴⠶⣟⣋⣉⣠⣤⣤⡤⠴⠶⠒⠛⠉⠉⠉
 ⣀⣀⣀⣀⣀⣀⣀⣀⣤⣤⣤⣤⣤⣤⣭⣽⣿⣿⣿⣿⣿⡇ ⣰⡟⠁  ⢠⡟ ⢀⣤⣄ ⠘⣧   ⠙⣷⡀ ⣿⣿⣿⣿⣿⣿⣭⣥⣤⣤⣤⣤⣄⣀⣀⣀⣀
            ⢀⣀⣠⣤⣤⣶⠶⢶⣿⣿⣿⣿⠆ ⢻⣇   ⠸⣇ ⠘⠿⠟ ⢀⡿   ⢀⣿⠃ ⢾⣿⣿⣿⣿⣷⠶⢶⣦⣤⣤⣀⣀⣀
  ⣀⡠⠤⠶⠒⠛⠋⠉⣀⣤⡴⠶⢟⣻⣽⣿⠟⠋    ⠻⣷⣄⡀ ⠹⢦⣄⣀⣤⠾  ⣀⣴⡿⠃    ⠈⠛⢿⣿⣽⣛⠷⠶⣤⣄⡈⠉⠛⠓⠲⠦⠤⠤⣀⣀⡀
       (full pink/purple winged eye renders in your terminal when you run it)
```

> ⚠️ **Use only on addresses, usernames and domains you own or are explicitly
> authorized to test.** VESTIGE is for auditing your own exposure, authorized
> assessments, and education. You are responsible for how you use it.

---

## What it covers

| Angle | Tools |
|---|---|
| Account existence by email | `holehe`, `mailaccess` |
| Email / username availability | `socialscan` |
| Breaches & leaked credentials | `h8mail`, `mailaccess` |
| Username enumeration across sites | `maigret`, `sherlock` |
| Domain reconnaissance | `theHarvester` |

## Requirements

- Python 3.9+
- [`pipx`](https://pipx.pypa.io/) (recommended) to install the underlying tools
  globally without touching system Python.

## Install

```bash
git clone <your-repo-url> vestige
cd vestige
chmod +x vestige.py

# install the underlying OSINT tools (via pipx)
./vestige.py install
```

Check what is present at any time:

```bash
./vestige.py check
```

## Usage

```bash
# run everything applicable to the identifiers you pass
./vestige.py scan -e you@example.com -u your_user -d your-domain.com

# build the merged, noise-filtered report when the scan finishes
./vestige.py scan -e you@example.com -r

# merge the logs of the most recent run (or a specific folder)
./vestige.py report
./vestige.py report vestige_YYYYmmdd_HHMMSS
```

Each run writes to a timestamped `vestige_*/` folder: one `<tool>.log` per tool,
plus `report.txt` with a **KEY FINDINGS** section and the cleaned full output.

Flags for `scan`: `-j N` (parallelism), `-t SECONDS` (per-tool timeout),
`-r` (build the report afterwards). Global: `--no-color`.

## API keys (optional, recommended)

Some tools return much more with API keys. VESTIGE loads a `.env` automatically.

```bash
cp .env.example .env
# edit .env and paste your own keys, then just run normally
```

- `GITHUB_TOKEN` — free; enables `mailaccess` commit search.
- `HIBP_API_KEY` — paid; real breach data.
- `BREACHDIRECTORY_API_KEY` — free tier via RapidAPI.

`theHarvester` uses its own file at `~/.theHarvester/api-keys.yaml` (not `.env`).
See [`theHarvester-api-keys.example.yaml`](theHarvester-api-keys.example.yaml)
for which providers are free and worth setting.

**Never commit real keys or results** — `.gitignore` already excludes `.env`,
the `vestige_*/` result folders, and all logs.

## Credits

VESTIGE merely orchestrates these projects — all credit for the actual OSINT
work goes to them: holehe, mailaccess, socialscan, h8mail, maigret, sherlock
and theHarvester. Please respect each project's own license and terms.

## License

MIT — see [LICENSE](LICENSE).
