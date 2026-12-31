<p align="center"><img src="https://raw.githubusercontent.com/yixuanxu-ai/vanilla/main/assets/vanilla-banner.png" alt="vanilla" width="420"></p>

# blocks

The registry of **blocks**, [vanilla](https://github.com/yixuanxu-ai/vanilla)'s package manager for blocks (layers).

**Website: <https://yixuanxu-ai.github.io/blocks/>**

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

There is no server. Accounts are GitHub accounts, and everything else is this repository:

1. `blocks upload` puts the `.blk` in a secret gist of the uploader and opens an issue titled `publish <user>/<package>@<version>`.
2. [`publish.yml`](.github/workflows/publish.yml) runs [`registry/publish.py`](registry/publish.py). It checks that the issue's author
   is the publisher and owns the gist, that the file matches the request's SHA-256, and that the package passes
   [`registry/blk.py`](registry/blk.py): the format, and a static check of the code (never run). It also checks that the version is new.
3. The file and its record go to the [`registry`](../../tree/registry) branch. The workflow answers on the issue, closes it and
   rebuilds the website ([`site.yml`](.github/workflows/site.yml)), which serves `files/` and `api/` next to the pages. Then
   `blocks upload` deletes the gist.

The marketplace around it is built the same way:

- **Ratings**: a star on a package's page (or `blocks rate`) opens an issue titled `rate <publisher>/<package>`;
  [`rate.yml`](.github/workflows/rate.yml) runs [`registry/rate.py`](registry/rate.py), which keeps one rating per account in `ratings/`.
- **Downloads**: each file is also an asset of its package's GitHub release, which `blocks pull` downloads first; once a day
  [`stats.yml`](.github/workflows/stats.yml) stores GitHub's totals in `stats/downloads.json` and rebuilds the site (top, trending,
  rising, the blocks of the day and the publishers' GitHub profiles).
- **Organizations** publish through their public members (`blocks upload --org`), checked with GitHub at each upload.
- **Pictures** (a logo and up to 6 images) are uploaded beside the package, checked (PNG, JPEG or WebP; only headers are read) and
  stored in `media/`.

`registry/blk.py` is the same file as vanilla's `src/vanilla/blocks/_blk.py`; [`check.yml`](.github/workflows/check.yml) fails if they
differ. A package's code may only use `vanilla.nn`/`vanilla.blocks` and pure standard modules. That is a filter, not a sandbox: pull
packages from people you trust, and report anything suspicious in an issue.

| Path | |
|---|---|
| `registry/` | the upload, rating and statistics jobs (standard library only) |
| `site/` | the website's builder, pages and style (a marketplace in vanilla's look) |
| `examples/conv-blocks/` | the example package: `ConvBlock`, `Bottleneck`, `CSPBlock`, `SPPF` |
| `tests/` | `python -m unittest discover -s tests` |

## License

AGPL-3.0-or-later. Each package has its own license, given in its `blocks.yml`.
