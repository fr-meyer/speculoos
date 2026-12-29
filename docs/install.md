# Installing Speculoos

Speculoos is currently distributed as a GitHub Release and installable Python
project from the repository tag. Do not publish it to PyPI or another package
index until the repository visibility, security posture, and credential path are
explicitly approved.

While the repository is private, the install commands require GitHub access.
Configure Git authentication through your local credential helper and keep
credentials out of install URLs.

## Recommended Install

Install the current release with `pipx` from the Git tag:

```bash
pipx install "git+https://github.com/fr-meyer/speculoos.git@v0.7.0"
```

Verify the installed command:

```bash
speculoos --version
speculoos --help
```

Upgrade to a newer approved tag by reinstalling or forcing a pipx upgrade from
that tag:

```bash
pipx install --force "git+https://github.com/fr-meyer/speculoos.git@v0.7.0"
```

## Development Checkout

For local development from a checkout:

```bash
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m unittest discover -s tests
./.venv/bin/speculoos --version
./.venv/bin/speculoos --help
```

## Package Index Policy

PyPI publication is intentionally deferred. A package-index release needs a
separate task and fresh approval for:

- repository/publication readiness;
- package metadata and red-list scan;
- package-index credential storage;
- token handoff through a secret-safe path;
- release verification from a clean environment.
