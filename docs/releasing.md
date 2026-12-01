# Releasing WhyKit

A numbered checklist for the maintainer who cuts a package release. Each step
names the evidence to look at before moving on. Nothing here runs by itself:
the release workflow starts only when a `v*` tag is pushed, and pushing that
tag is the maintainer's decision alone.

The repository-visibility checklist lives in the
[release checklist](../.github/RELEASE.md); this page covers the package.

## What the pipeline already guarantees

Every pull request and every push to `main` runs the `package` job in
[`ci.yml`](../.github/workflows/ci.yml). It:

- builds the wheel and sdist **twice** with `SOURCE_DATE_EPOCH` set to the
  commit time and fails unless both builds are byte-identical;
- runs [`scripts/check_dist.py`](../scripts/check_dist.py), which checks the
  version, `py.typed`, every vault-template file, PEP 639 licence metadata,
  zero runtime dependencies, PyPI-safe README links and the sdist allowlist;
- runs `twine check --strict`;
- installs the wheel into a clean environment on the **lowest supported
  Python** (3.11) and the sdist on 3.12, then runs `init`, `lint` and `doctor`;
- generates a CycloneDX SBOM of the clean wheel install, checks that it lists
  WhyKit at the built version and nothing else, and keeps the archives and
  SBOM as the `distributions` workflow artifact for 14 days.

The [release workflow](../.github/workflows/release.yml) reruns all CI gates on
the tagged commit, then a `build` job with no publishing credential repeats the
reproducible build, the checks and the SBOM, and uploads them. That job lives
in [`release-build.yml`](../.github/workflows/release-build.yml), and every pull
request runs it as a dry run, so a broken release step fails in review rather
than on tag day. Only a tag run adds the two release-only checks (the tag is on
`main`, the tag matches `__version__`); a dry run cannot publish, because the
publish job exists only in the release workflow. Only the
`publish` job, gated by the `pypi` environment, holds the OIDC token. It
downloads the checked archives, never rebuilds them, and uploads them with
[PEP 740](https://peps.python.org/pep-0740/) attestations through PyPI trusted
publishing. No API token exists anywhere.

## One-time setup

Use uv 0.13.4 or newer for local release tooling; the project refuses older
versions. CI pins uv 0.13.5, the lockfile carries a fixed certifi bundle, and
the composite Action bootstraps pip 26.2.2 from a SHA-256-pinned wheel before
its first package-index request. The PyPI publish Action is pinned to v1.14.3,
which fixes its certifi and Sigstore runtime. These floors follow the
[PSF certificate incident guidance](https://discuss.python.org/t/information-for-python-users-regarding-emudhra-emsign-ca-certificate-security-incident/109576).

1. **Create the `pypi` environment** in the repository settings before any tag
   exists. Restrict deployments to tags matching `v*` and add a required
   reviewer. A workflow that references a missing environment creates it
   without protection rules.
2. **Configure the PyPI trusted publisher.** For the first upload, add a
   pending publisher on PyPI: project `whykit`, owner `CometWeb-io`,
   repository `whykit`, workflow `release.yml`, environment `pypi`. A pending
   publisher does not reserve the name. Follow the
   [PyPI guide](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/).
3. **Protect version tags.** Add a tag ruleset for `v*` that limits creation to
   the maintainer and blocks deletion and updates, so a published version
   cannot be re-pointed.

   GitHub's `Restrict creations` rule allows matching tag creation only to
   actors on that ruleset's bypass list. Such a creation is a ruleset bypass,
   even when the actor is the intended maintainer. If the release must involve
   no bypass, the current rule does not provide a way to create the tag: stop
   and resolve the policy explicitly. Do not disable the rule or broaden access
   merely to make a release pass. The separate immutable-tag rule must have no
   bypass for updates or deletion. If the owner explicitly authorizes the
   creation-only exception, record that bypass; it does not replace CI or the
   separate approval for the `pypi` environment.

## Cut a release

1. **Pick the version.** The data contract, the CLI and the lint rule codes are
   the public API. A renamed rule code or a format migration is a breaking
   change; see [`CHANGELOG.md`](../CHANGELOG.md).
2. **Open a release pull request** that changes only release bookkeeping:
   - set `__version__` in `src/whykit/__init__.py` to the final version, with
     no `.dev` suffix;
   - update the source version in [`README.md`](../README.md); keep the PyPI
     install command unversioned until step 9 verifies the new version. Do not
     replace confirmed package availability with a pre-publication notice;
   - move the `[Unreleased]` entries into a dated section using the
     [changelog template](#changelog-section-template) below.
3. **Rehearse locally from a clean checkout** of the release branch:

   ```bash
   uv sync --locked
   uv run python -m unittest discover -s tests
   python3 scripts/release_rehearsal.py
   ```

   [`scripts/release_rehearsal.py`](../scripts/release_rehearsal.py) checks
   that the tree is clean at the commit, computes the version from the
   changelog and compares it with `__version__`, builds the wheel and sdist
   twice with `SOURCE_DATE_EPOCH` from the commit, runs `check_dist.py` and
   `twine check --strict`, installs the wheel into a fresh environment for
   every supported Python installed on your machine (and the sdist once), runs
   `init`, `lint`, a strict `lint` and `trace` of the Northline example and an
   MCP client that lists the tools, writes release notes from the changelog,
   and prints the tag commands for step 6. It never tags, pushes or uploads.
   `uv` runs offline; pass `--online` once if the cache is cold. Use
   `--skip-build` to check only the version and notes, and
   `--python 3.11` to limit the smoke to one interpreter.

   A missing local `origin/main` reference leaves the main-containment gate
   pending; the script does not fetch it. MCP smoke requires a nonempty export
   of the locked dependencies and stops if that export fails.

   It prints one SHA-256 per archive. Keep them; step 7 compares against them.
   The archives stay in the work directory it names, outside the checkout.
   Before the version bump the rehearsal reports PENDING steps (a `.dev`
   version, an undated changelog section) and still exits 0; only a run that
   passes all local checks is the one whose digests step 7 must match. A local
   pass does not establish remote CI, protection rules or publication readiness.

   When the release candidate is an ancestor of current `main`, its checkout
   and the checkout containing the current rehearsal tool can differ. Run the
   current tool with `--root /path/to/clean-candidate --commit <full-sha>`.
   Its ancestry check uses the candidate checkout's last-fetched `origin/main`;
   refresh that reference first. Do not substitute `main`'s current SHA for the
   candidate: it can contain unreleased code and a different package version.
4. **Merge the pull request** once every required check is green. Then confirm
   that CI on the resulting `main` commit is green too; the release reruns the
   same gates and will fail if they do not pass there. If the candidate is a
   separate commit rather than the merge commit, preserve it in main's history
   with a merge commit and verify ancestry afterwards. Squash or rebase merging
   does not preserve the candidate SHA.
5. **Check the exact candidate in GitHub Actions.** Once the release commit
   exists on `main`, open a separate PR to update `CANDIDATE_SHA` and every
   candidate checkout in [the workflow](../.github/workflows/candidate-check.yml)
   to that same full SHA. Keep the candidate SHA when merging this workflow
   update. Run `Release candidate check` from the protected default branch
   with the expected version and both archive digests from step 3. It verifies
   main ancestry, runs
   candidate tests and the history scan, and builds candidate-bound archives
   and an SBOM without publish permissions. Download its artifact; confirm the
   SBOM lists only `whykit` at the release version. The build fails if either
   archive differs from step 3. A main CI artifact is valid for this purpose only when
   it was built from the exact candidate SHA. The manual check is pre-tag
   evidence, not a replacement for the release workflow's own tag checks.
   Recheck the remote tag and PyPI version immediately before tagging; the
   manual workflow's tag check is a snapshot, not a reservation.
6. **Tag the exact candidate and push the tag.** This is the irreversible step:
   a version uploaded to PyPI can be yanked but never replaced. The rehearsal
   prints these commands with the commit filled in.

   ```bash
   (
     set -e
     git fetch origin main --no-tags
     git merge-base --is-ancestor <candidate-sha> origin/main
     git tag -a vX.Y.Z -m "WhyKit X.Y.Z" <candidate-sha>
     git push origin vX.Y.Z
   )
   ```

7. **Watch the release run.** The `build` job writes the archive digests to the
   run summary. They must match the digests from step 3: the build is
   reproducible, so a difference means the tagged tree is not the one you
   rehearsed. Stop and do not approve the deployment if they differ.
8. **Approve the `pypi` deployment** only after the `build` job is green and
   the digests match.
9. **Verify the published release:**
   - the PyPI project page renders the README, its links (pointing at the
     `vX.Y.Z` tag) and the overview image, and shows the expected licence,
     classifiers and project URLs;
   - each file on PyPI shows a provenance attestation from
     `CometWeb-io/whykit`, workflow `release.yml`;
   - the SHA-256 digests on PyPI equal those from step 7;
   - a clean install works: `uv tool install whykit==X.Y.Z`, then
     `whykit --version`, `whykit init` into an empty directory and `whykit lint`
     there.
10. **Keep the SBOM.** Download the `release-sbom` artifact before it expires and
    attach it to the GitHub Release, if you create one.
11. **Open the next development cycle** in a follow-up pull request: bump
    `__version__` to the next `.dev0`, start an empty `[Unreleased]` section,
    and keep the PyPI installation instructions current. Never recommend an
    unpublished version in an index-install command.

## If something goes wrong

- **A gate fails before publishing.** Fix it on `main` through a pull request.
  Keep the failed tag as evidence; release tags cannot be deleted or moved.
  Choose a new version and a new tag for the fixed commit, even when no upload
  happened. Rerun the release checks and compare the new artifact digests.
- **A broken version reached PyPI.** Yank it on PyPI with a reason, publish a
  fixed patch version, and record both in the changelog. Never reuse a
  version number.

## Keeping the build reproducible

- `hatchling` and `hatch-fancy-pypi-readme` are pinned exactly in
  `[build-system]`. Bump them deliberately in their own pull request; the CI
  rebuild check confirms the new backend is still deterministic.
- `SOURCE_DATE_EPOCH` must come from the commit (`git log -1 --format=%ct`),
  never from the clock.
- The README on PyPI links to GitHub at the release tag, so a published
  version keeps pointing at the docs it shipped with. Two metadata hooks do it:
  `[tool.hatch.metadata.hooks.fancy-pypi-readme]` in `pyproject.toml` rewrites
  relative links to `main`, then [`hatch_build.py`](../hatch_build.py) repins
  them to `vX.Y.Z` when the version has no `.dev` or local segment. The tag is
  derived from the version, not from Git, so the sdist and the wheel built from
  it agree and the build stays reproducible; the release workflow already
  refuses a tag that differs from `__version__`. Development builds keep
  `main`. `check_dist.py` fails the build if a relative link survives or a
  repository link uses the wrong ref.

## Changelog section template

The integrator keeps `[Unreleased]` current during development. At release
time its entries move under a heading of this shape; drop subsections that are
empty.

```markdown
## [X.Y.Z] - YYYY-MM-DD

### Breaking changes
- Renamed lint rule codes, format migrations, removed CLI options. Each entry
  says what an existing vault or pipeline has to change.

### Added
### Changed
### Deprecated
### Removed
### Fixed
### Security

[X.Y.Z]: https://github.com/CometWeb-io/whykit/compare/vPREVIOUS...vX.Y.Z
```

For the first package release there is no previous tag; link the tag itself
instead: `https://github.com/CometWeb-io/whykit/releases/tag/vX.Y.Z`.
