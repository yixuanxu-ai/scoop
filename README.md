<p align="center"><img src="https://raw.githubusercontent.com/yixuanxu-ai/vanilla/main/assets/vanilla-banner.png" alt="vanilla" width="420"></p>

# blocks

The registry of **blocks**, [vanilla](https://github.com/yixuanxu-ai/vanilla)'s package manager for blocks (layers).

**Website: <https://blocks.yixuan.bot.nu/>**

blocks comes with vanilla (`pip install pyvanilla`):

```bash
blocks pull yixuanxu-ai/conv-blocks@0.1.0      # then blocks.ConvBlock(...) in a model
blocks init my-blocks                          # start a package
blocks build                                   # build/ and dist/my-blocks-0.1.0.blk
blocks upload dist/                            # publish as <your GitHub name>/my-blocks@0.1.0
```

The client is in vanilla: [`src/vanilla/blocks/`](https://github.com/yixuanxu-ai/vanilla/tree/main/src/vanilla/blocks). This repository
is the registry: the checks, the storage and the website.

## How it works

The registry runs on its own server, [`server/app.py`](server/app.py) (FastAPI, one process behind Caddy), with its own accounts:

- **Accounts** are a name and a password (scrypt; no email), in SQLite ([`server/accounts.py`](server/accounts.py)). The website keeps
  a session cookie; `blocks login` gets an API key that lasts two weeks. **Organizations** have owners and members; every member can
  publish under the organization's name.
- **Uploads** (`blocks upload`) send the `.blk` and its pictures with an API key. The server checks the package with
  [`registry/blk.py`](registry/blk.py), the same file as vanilla's `src/vanilla/blocks/_blk.py` ([`check.yml`](.github/workflows/check.yml)
  fails if they differ): the format, and a static check of the code (never run). Pictures are checked by their headers. A published
  version never changes.
- **Ratings** are one per account and package; **downloads** are counted per package per day, with nothing about who downloaded.
- **The website** (discover, search, package and publisher pages, accounts) is rendered by [`site/build.py`](site/build.py)'s functions.
  `blocks pull` reads `api/index.json`, `api/<publisher>/<package>.json` and `files/...` from the same server.

Run it: `BLOCKS_DATA=~/blocks-server/data python server/app.py` (127.0.0.1:8095). [`server/migrate.py`](server/migrate.py) moved the
packages published through the old GitHub-issue registry (the `registry` branch) into it.

| Path | |
|---|---|
| `server/` | the registry server: accounts, uploads, ratings, pages |
| `registry/` | the package checks (`blk.py`, shared with vanilla) and storage |
| `site/` | the website's builder, pages and style (a marketplace in vanilla's look) |
| `examples/conv-blocks/` | the example package: `ConvBlock`, `Bottleneck`, `CSPBlock`, `SPPF` |
| `tests/` | `python -m unittest discover -s tests` |

## License

AGPL-3.0-or-later. Each package has its own license, given in its `blocks.yml`.
