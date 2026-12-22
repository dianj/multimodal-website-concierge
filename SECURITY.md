# Security

This is a portfolio demo that runs locally (the app and LM Studio on 127.0.0.1). It has no production deployment and
no supported release line; the `main` branch is the only version.

## Reporting a problem

Please open a GitHub issue, or, for anything that should not be public, use GitHub's private vulnerability report
("Security" tab → "Report a vulnerability").

## Dependencies

- `requirements.txt` lists the direct dependencies with version ranges. `requirements.lock` pins every package, direct
  and indirect, with its SHA-256 hashes. CI and the Docker image install from the lock with `--require-hashes`, so a
  changed or swapped file on the index fails the install.
- Regenerate the lock after changing `requirements.txt`:

  ```
  uv pip compile requirements.txt --universal --python-version 3.12 --generate-hashes -o requirements.lock
  ```

  `tests/test_supply_chain.py` fails while a requirement is missing from the lock or pinned outside its range, or
  while `requirements-dev.txt` pins a locked package at another version.
- Dependabot opens weekly pull requests for Python packages, GitHub Actions and the Docker base image.
- The Docker base image is pinned by digest, and the build applies the Debian security updates published since then.
  CI scans the built image with Trivy (run from its own image, pinned by digest) and fails on any HIGH or CRITICAL
  finding that has a fix.
- CI runs `pip-audit` on the lock and fails on any known vulnerability that is not listed below.

## Known advisories accepted for now

| Advisory | Package | Why it is accepted for now |
|---|---|---|
| CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) | pillow 13.0.0 | `ImageMath` integer divide or modulo of `INT32_MIN` by `-1` crashes the process (a mode-`I` image from a crafted TIFF). |

The app uses pillow only to open an uploaded image and scale it down before it goes to the model
(`concierge/images.py`: `Image.open`, `thumbnail`); it never calls `ImageMath`, and neither do its dependencies. No
fixed pillow version exists yet (2026-12-22): CI ignores this advisory until one does; then remove the ignore and
upgrade pillow in the lock.

## What the app does about its own risks

Whitelisted tools over a JSON site state (no generated HTML), the whole-site contrast audit, the calibrated sign-off
gate before an approval ticket, upload size and audio length limits, request limits per address, sessions with a cap,
and error replies without internal details are described in the README and in `docs/ARCHITECTURE.md` and
`docs/DECISIONS.md`.
