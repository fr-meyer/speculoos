# Installing Speculoos

Speculoos is currently distributed as a GitHub Release and installable Python
project from the repository tag. Do not publish it to PyPI or another package
index until the repository visibility, security posture, and credential path are
explicitly approved.

## Recommended Install

Install the current release with `pipx` from the Git tag:

```bash
pipx install "git+https://github.com/fr-meyer/speculoos.git@v0.5.11"
```

Verify the installed command:

```bash
speculoos --version
speculoos --help
```

Upgrade to a newer approved tag by reinstalling or forcing a pipx upgrade from
that tag:

```bash
pipx install --force "git+https://github.com/fr-meyer/speculoos.git@v0.5.11"
```

## Development Checkout

For local development from a checkout:

```bash
./.venv/bin/python -m unittest discover -s tests
PYTHONPATH=src ./.venv/bin/python -m speculoos --version
PYTHONPATH=src ./.venv/bin/python -m speculoos --help
```

## Package Index Policy

PyPI publication is intentionally deferred. A package-index release needs a
separate task and fresh approval for:

- repository/publication readiness;
- package metadata and red-list scan;
- package-index credential storage;
- token handoff through a secret-safe path;
- release verification from a clean environment.
