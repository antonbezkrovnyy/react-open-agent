# Vendored source

- Upstream: `https://gitlab.jet.su/axel-pro/logiq/mpsiem-xp-converter`
- Upstream `master` at inspection: `cb7265b4a237b120c275060d745c6e8d8eb7ac0a`
- Source supplied as `mpsiem-xp-converter-master.zip`.
- Runtime sources and tests were copied without algorithmic changes.
- Local packaging was converted from Poetry to the monorepo `uv`/Hatch style.
- Pydantic imports use the `pydantic.v1` compatibility namespace so the original v1 models run on the monorepo Pydantic 2 dependency.
- One unused `curses.ascii.isascii` import was removed because Windows Python has no `_curses`; it had no call sites.

The supplied archive contained no upstream LICENSE file. Keep upstream authorship and this provenance record intact.
