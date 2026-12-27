<p align="center"><img src="https://raw.githubusercontent.com/yixuanxu-ai/vanilla/main/assets/vanilla-banner.png" alt="vanilla" width="420"></p>

# scoop

The registry of **scoop**, [vanilla](https://github.com/yixuanxu-ai/vanilla)'s package manager for blocks (layers).

**Website: <https://yixuanxu-ai.github.io/scoop/>**

scoop comes with vanilla (`pip install pyvanilla`):

```bash
scoop pull yixuanxu-ai/conv-blocks@0.1.0      # then scoop.ConvBlock(...) in a model
scoop init my-blocks                          # start a package
scoop build                                   # build/ and dist/my-blocks-0.1.0.sop
scoop upload dist/                            # publish as <your GitHub name>/my-blocks@0.1.0
```

The client is in vanilla: [`src/vanilla/scoop/`](https://github.com/yixuanxu-ai/vanilla/tree/main/src/vanilla/scoop). This repository
is the registry: the checks, the storage and the website.

## How it works

There is no server. Accounts are GitHub accounts, and everything else is this repository:

1. `scoop upload` puts the `.sop` in a secret gist of the uploader and opens an issue titled `publish <user>/<package>@<version>`.
2. [`publish.yml`](.github/workflows/publish.yml) runs [`registry/publish.py`](registry/publish.py). It checks that the issue's author
   is the publisher and owns the gist, that the file matches the request's SHA-256, and that the package passes
   [`registry/sop.py`](registry/sop.py): the format, and a static check of the code (never run). It also checks that the version is new.
3. The file and its record go to the [`registry`](../../tree/registry) branch. The workflow answers on the issue, closes it and
   rebuilds the website ([`site.yml`](.github/workflows/site.yml)), which serves `files/` and `api/` next to the pages. Then
   `scoop upload` deletes the gist.

`registry/sop.py` is the same file as vanilla's `src/vanilla/scoop/_sop.py`; [`check.yml`](.github/workflows/check.yml) fails if they
differ. A package's code may only use `vanilla.nn`/`vanilla.scoop` and pure standard modules. That is a filter, not a sandbox: pull
packages from people you trust, and report anything suspicious in an issue.

| Path | |
|---|---|
| `registry/` | the upload checks (standard library only) |
| `site/` | the website's builder, pages and style (pypi.org's layout, vanilla's look) |
| `examples/conv-blocks/` | the example package: `ConvBlock`, `Bottleneck`, `CSPBlock`, `SPPF` |
| `tests/` | `python -m unittest discover -s tests` |

## License

AGPL-3.0-or-later. Each package has its own license, given in its `scoop.yml`.
