# Releasing FlightCheck

**Retained published a2 checkpoint.** Distribution `flightcheck`, executable `flightcheck`, and internal module `flightcheck_cli` are published as version `0.1.0a2` ([PyPI](https://pypi.org/project/flightcheck/0.1.0a2/)). The release uses source `2ee1a5325a6e80d466190918391f4e79cbb85c01`, prepare run `44950505267` and immutable artifact `14725706386`. Public wheel/sdist bytes, fresh public-index installation/setup and exact-wheel local/real SSH startup, recovery and browser rendering are verified within their recorded scope. Published tags and bytes remain immutable: do not rebuild or replace them or infer authorization for another upload. The [native qualification report](../claude-trial-report.md#accepted-native-app-scope) retains the bounded four-interface scope that closed #14, including the owner-accepted manual prepare/check/footer limitation; it does not promise automatic interception or qualify every future version/runtime.

Before treating a README PyPI pin as available and verified, confirm actual publication and fresh public-index installation of that exact release. Shared Setup retains the Git/source alternative. Do not recommend an index package based only on its name. Existing project files and the selected project Python survive uninstalling the global CLI. The CLI supports fresh setup and identical repeats, and 0.2.1 introduced [explicit reviewed project upgrades](../../setup/README.md#upgrade-a-configured-project). Project removal, runtime management and the proposed AI resource interview have separate lifecycle and configuration requirements.

## Source layout and local builds

The importable application lives in `src/flightcheck_cli/`, with the installed import `flightcheck_cli` and console command `flightcheck`. Canonical workflow assets live in [`workflow/`](../../workflow/), with adoption examples in `examples/`. Use the [non-editable contributor installation](../../CONTRIBUTING.md#local-non-editable-installation) to build and independently check the wheel and the sdist-derived wheel. The release preparation command below additionally verifies artifacts and records their provenance.

### Backend and source identity

Keep the existing PEP 517 backend. Each custom step in `build_backend.py` serves a specific purpose.

- Immutable source capture uses `git archive` and the actual clean Git HEAD commit and tree. An uncommitted build requires the explicit `FLIGHTCHECK_BUILD_DEVELOPMENT=1` opt-in and creates a separately labeled immutable development snapshot with the original base revision. Archive links and special files are rejected.
- The manifest binds the distribution and version, source revision and tree, archive and raw commit SHA-256 digests, and staged CLI file hashes. `source-commit.txt` contains the raw Git commit object. The CLI can reconstruct the commit and compare the complete Git tree with the manifest before loading the shared installer.
- Temporary staging copies the CLI modules, `manifest.json`, `source.tar`, `source-commit.txt`, README, license and generated packaging configuration into a fresh directory. No generated package resources are written into the source checkout.
- Setuptools handles ordinary metadata generation, package discovery, the console entry point, and wheel and sdist construction. Staging changes the sdist's backend to `setuptools.build_meta`. The unpacked sdist contains the already captured resources and can build its wheel offline without the original checkout or `.git`.

Standard setuptools package data can include these resources and `importlib.resources` can read them in the installed application. These facilities do not establish immutable Git source capture, generate the manifest and raw commit object, or verify their correspondence to the staged CLI bytes. Those guarantees would need an equivalent reviewed implementation in any alternative backend. The current backend delegates ordinary packaging to setuptools and retains the custom capture and staging steps. No replacement is warranted by the source layout alone.

Editable installation is unsupported. The custom backend has no PEP 660 `build_editable` hook and the generated, pinned resources are part of the installed application's contract. A `src/` layout by itself provides no such resources to an editable import.

### Embedded archive scope and size

The [published 0.2.2 distribution](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.2) uses source commit `1b6796bb179e4244e96b816abf3884575d815d83` and tree `0447d620c37cc901585939ff32cb939383215d05`. Measurements below are from the retained immutable artifacts accepted in [#122](https://github.com/spring-labs-inc/FlightCheck/issues/122) and [#124](https://github.com/spring-labs-inc/FlightCheck/issues/124#issuecomment-7791413402).

| Artifact or content | Bytes | SHA-256 |
| --- | ---: | --- |
| `flightcheck-0.2.2-py3-none-any.whl` | 1,594,306 | `7a2ca7d999662158080c634f464d37ed60903b08376ba3ec409cf57d3257c797` |
| `flightcheck-0.2.2.tar.gz` | 1,570,298 | `a03a65add065d0172015fd12c9208a6da5b40d6550216a5c2770a23ecddfaa1a` |
| Embedded `source.tar` (uncompressed) | 5,990,400 | `9b0c23eedba1984e6db7e5c73bb1bacab46b6d39eeed0cf40c067f4f400e16af` |
| Compressed `source.tar` member inside the wheel | 1,433,609 | |

The tar contains 370 members, comprising 309 regular files and 61 directories. The regular file bodies total 5,711,936 bytes. The archive member accounts for about 90% of the compressed wheel size.

The canonical `setup/manifest.json` lists 95 installation records referencing 87 unique source files, totaling 1,964,349 bytes of regular file bodies in this archive. These direct installation inputs include `setup/install.py`, workflow scripts, instructions and reviewer definitions, status-card assets, required documentation, examples and selected CLI modules. The installed CLI also uses distribution metadata and the embedded manifest, archive and commit. The manifest count describes direct installation inputs and does not establish a minimal runtime dependency inventory.

The complete source includes additional CLI, contributor tests, documentation, release tools, benchmarks and example material. These support provenance, source auditing and rebuilding. Some of these paths are unrelated to a particular project's setup. Keeping the entire tree ensures that `src/flightcheck_cli/source.py:installer` can verify `git write-tree` against the manifest before loading `setup/install.py`, and `tools/release.py:source_payload` can independently recompute the same tree and verify the canonical installation inventory. The complete archive supports source reconstruction without a retained checkout. The distribution stages one raw Git commit object in `source-commit.txt` alongside the corresponding source tree in `source.tar`, without Git history.

Trimming the archive to the installation manifest would change the reconstructed tree and break those exact-source checks. The measured transfer cost does not justify weakening them or designing a separate source attestation and resource inventory. Retain the full archive and canonical installer. Revisit the architecture if a concrete size, maintenance or rebuilding problem warrants an equivalent provenance design.

### Python and platform evidence

The distribution declares `requires-python = ">=3.9"` and POSIX in `pyproject.toml`. The CLI and its configured-project receipt/card helpers retain the Python 3.9+ on POSIX compatibility floor. Contributor qualification and release preparation require Python 3.11+ for their pinned tooling, including the maintainer scripts' use of `tomllib`. A project uses its own existing persistent interpreter, separately from the installed FlightCheck tool.

| Accepted scope | Observed environment and operations |
| --- | --- |
| [0.2.2 release](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.2) | Linux x86_64, Python 3.13.18 contributor qualification. macOS, Python 3.13.18, isolated published wheel and sdist-derived wheel setup and Doctor, including public package installs. |
| [#122](https://github.com/spring-labs-inc/FlightCheck/issues/122) | ARM64 Omarchy guest under Parallels, Python 3.14.7, published 0.2.2 wheel, setup and Doctor, retained adopter runtime and a native Codex CLI flight with independent review and card observations. |
| [#124](https://github.com/spring-labs-inc/FlightCheck/issues/124#issuecomment-7791413402) | Plain Arch Linux x86_64, Python 3.14.10, frozen 0.2.2-1 recipe, clean-chroot build and pacman installation, installed flight, review and card observations, and system/adopter Python separation through upgrade and removal. |
| [0.2.0 Homebrew formula](../../setup/README.md#homebrew-macos-apple-silicon) | macOS Apple silicon, Python 3.13.18, isolated clean installation and upgrade preserving configured project files. |

A targeted minimum-version check uses an existing Python 3.9.6 on macOS with separate fresh tool and project environments. Build the candidate wheel using the contributor tools, install it offline under Python 3.9, and run the installed import, explicit setup preview/apply and Doctor from outside the source checkout. Retain its actual artifact identity, interpreter, commands and outcome with the flight evidence. This check addresses a runtime compatibility gap in the earlier observations, and does not exercise Python 3.9 build tooling or an actual coding-client flight. The #99 development wheel built from commit `60d6758e8a55643fdc595f828550685cad834877` (SHA-256 `7d35556543778ceb0d4177901792b12262792eb5d003f9ee18ad5973fa707305`) passed that installed import, explicit setup and Doctor check on macOS 27.2.1 arm64, using Python 3.9.6 for both isolated environments.

Keep the declared floor and platform limits. The accepted artifact observations apply to the recorded operations, versions and environments. Each new release requires its own applicable review and installation evidence. Native Windows is unsupported, [WSL 2 is experimental](../wsl-setup.md), and the `py3-none-any` wheel tag does not establish cross-platform runtime qualification. The earlier observations are also insufficient to qualify a new client, host or distribution channel.

## Local owner review

Use Python 3.11+ for these maintainer scripts (tested here on macOS/Python 3.13). See the [Python and platform evidence](#python-and-platform-evidence) for the separate application compatibility floor and observed environments.

```sh
umask 077
python3 -m venv /private/tmp/flightcheck-release-tools
/private/tmp/flightcheck-release-tools/bin/python -m pip install -r requirements.release.txt
/private/tmp/flightcheck-release-tools/bin/python -B tools/release.py prepare --review --output /private/tmp/flightcheck-review-artifacts
/private/tmp/flightcheck-release-tools/bin/python -B tools/release.py verify --artifacts /private/tmp/flightcheck-review-artifacts
```

Choose fresh paths you own outside the checkout; the `/private/tmp/` paths above are writable macOS examples, not existing release identities. Keep the tools environment separate from the new output directory. Review mode labels the artifacts ineligible for publication, including when used on a clean checkout. Uncommitted source is embedded as an explicitly labeled immutable development snapshot. `verify --require-release` and the publication gate reject it. Logs retain the native build and strict Twine checks. The record binds both artifacts, their sizes/hashes, exact Git source/commit/tree, CLI resources and the exact license and notices from the source. Python package metadata uses the custom expression `LicenseRef-PolyForm-Perimeter-1.0.0` and names `LICENSE` as the license file. No command in `release.py` uploads packages or reads publishing credentials.

## Legacy documentation proposal

The `docs` command is the retained one-shot Git-to-PyPI proposal helper. It accepts only a legitimate unpromoted Git quickstart and returns a proposal with its exact expected old README digest. It never writes repository files. The current already-promoted README correctly refuses this operation; an error is not permission to replace that README or weaken the guard. Use reviewed documentation changes for future installation wording, preserving the approved visitor structure. Loopback metadata never establishes public availability.

For a suitable historical source copy only:

```sh
python3 -B tools/release.py docs --artifacts /private/tmp/flightcheck-review-artifacts > /private/tmp/README-pypi-proposal.json
```

## Owner setup before any public upload

For future releases, follow this manual process under their own approval. The recorded a2 identity above is not permission to rebuild or republish its immutable bytes:

1. Confirm control and availability of `flightcheck` through the owner's PyPI account, with 2FA and minimal maintainers. A 404 does not reserve the name. Record the agreed release version and publication date. Verify that the wheel and sdist contain the exact source [license and required notice](../../LICENSE). For historical artifacts, retain the license and notices that shipped with those artifacts.
2. Configure a normal or pending Trusted Publisher for this repository, workflow `release.yml`, environment `pypi`. Configure that GitHub environment **before** publication with required human reviewers. Keep release-tag creation restricted to authorized maintainers. A pending publisher is not a successful public release.
3. Before enabling publication, qualify **both local and SSH status cards using the exact retained release wheel** on the browser machine (including the real SSH profile). Confirm that startup/recovery verifies the current task and candidate before emitting a usable link, and record successful browser rendering of both cards. Retain the wheel digest, source SHA, commands, URLs and owner observations with the release review. Automated loopback/SSH fixtures supplement this acceptance; they do not replace it. Earlier development-wheel acceptance does not qualify newly built release bytes. Keep publication disabled until both pass; see [status-card startup](../status-card.md). The closed #14 qualification remains limited to its recorded clients, runtimes and manual guard. These checks qualify the new release wheel separately; they do not reopen that native campaign.
4. Integrate and review the release-source, installation-guide and asset-channel preparation before creating the approved version tag on clean reviewed source. Configure repository variable `FLIGHTCHECK_PYPI_PUBLISH_ENABLED=true` only under a separate explicit publication grant. Keep it disabled during preparation. No long-lived PyPI token or `.pypirc` is needed.

The landed workflow has only `workflow_dispatch`; neither a push, tag nor GitHub release event uploads anything. Prepare is the default mode and has no OIDC write permission. Only the protected publish job has `id-token: write`, and that job performs no repository checkout or project-script execution. All actions are pinned to immutable commits.

## Build once, review, then publish the same bytes

The generic commands below require a newly approved version/tag and reviewed source. Replace `APPROVED_VERSION_TAG` and the approval identity placeholders with that release's actual values. They do not authorize creating a tag or running Actions now. Never rebuild or republish a2, and never move the published tag:

```sh
gh workflow run release.yml --ref APPROVED_VERSION_TAG -f mode=prepare -f tag=APPROVED_VERSION_TAG
```

Dispatch on the version tag so the run's source SHA equals the checked-out release source. The preparation job runs the same comprehensive two-shard qualification as contributors and retains the evidence in the `flightcheck-qualification` artifact. Once qualification passes, the job requires clean Git and the exact tag at HEAD, builds wheel/sdist, validates strict metadata/resources/notices, and uploads the immutable `flightcheck-release` artifact. Review/download it and retain the run ID, artifact ID, full source SHA and `release.json` SHA-256. Keep the original distributions; rebuilding would produce different bytes and is not a substitute for approval. Record this one release identity across all channels: distribution/version/tag, full source SHA, prepare run ID, immutable artifact ID, `release.json` hash, and both distribution filenames, sizes and SHA-256 digests. Later visitor-documentation commits do not rebuild or replace the published version.

A later, explicitly authorized dispatch uses those exact four reviewed identities:

```sh
gh workflow run release.yml --ref APPROVED_VERSION_TAG -f mode=publish -f tag=APPROVED_VERSION_TAG \
  -f reviewed_run_id=APPROVED_RUN_ID -f reviewed_artifact_id=APPROVED_ARTIFACT_ID \
  -f reviewed_source_sha=APPROVED_FULL_SOURCE_SHA -f reviewed_manifest_sha256=APPROVED_MANIFEST_SHA256
```

The verification job reads fresh GitHub run, workflow, artifact and environment records. It refuses a wrong run even when artifact hashes match; checks the approved source, repository, workflow, successful dispatch, artifact ID and required-reviewer environment; and verifies the entire downloaded payload. The publishing job downloads the same immutable ID, waits for protected-environment approval, rechecks manifest/distribution hashes, and invokes the pinned PyPA publisher with attestations. It never rebuilds. Missing API access or policy stays a blocker; do not substitute a fabricated context or remove the guard.

These workflow/publisher/environment interactions cannot be qualified locally without the later account setup, landed workflow, tag, actual Actions runs and explicit upload grant. Local tests exercise the policy evaluator, configuration and artifact behavior, not a real OIDC exchange or an enforced GitHub approval.

## Verify the published pin before announcing the release

Prepare and independently review the visitor quickstart for the intended version with the source. Source, tag and artifact freeze and explicit publication authorization remain separate gates.

After successful authorized publication, use the retained clean release directory. Follow the separately reviewed [Setup](../../setup/README.md) instructions for the exact approved public version in a fresh isolated application/tool environment before running the project checks below:

```sh
python3 -B tools/release.py verify-index --artifacts /private/tmp/APPROVED_RELEASE_DIRECTORY \
  --manifest-sha256 APPROVED_MANIFEST_SHA256 > /private/tmp/pypi-verification.json
cd /path/to/disposable-existing-project
flightcheck inspect .
flightcheck init . --agent claude
flightcheck doctor .
```

`verify-index` performs only GET requests to the exact public project/version and approved file URLs. It binds the retained manifest to the approved digest before parsing or network requests, checks filenames, hashes, lengths, yanked status and actual downloaded bytes, and rechecks the same retained identity before success. Registry redirects and nondefault public artifact origins are rejected before a destination request. Its output explicitly leaves a **fresh public-index installation** pending; metadata agreement alone does not prove installation. `--test-index http://127.0.0.1:PORT` is only for fixtures and produces `simulated_registry_match`, never public qualification.

In the reviewed isolated installation routes, verify both adapters as applicable, complete inventory, preservation of instructions/settings/dependencies, identical repeat, conflict/failure recovery, and installed runtime after global CLI removal. Retain the observed PyPI file digests and attestations. After publication, record that the reviewed install commands and actual PyPI rendering work on that exact public version before announcing or accepting the release as verified. Apply a legacy proposal only when its guarded historical input actually applies; preserve its expected old digest. Keep a source-install alternative in shared Setup. Another package or unpublished candidate with the same proposed name does not satisfy this step.

For existing early Git installs whose tool distribution was `flightcheck-cli`, retain the old artifact for rollback, uninstall that old tool, then install the new `flightcheck` distribution; both supply the same executable and can conflict on PATH. Do not force-overwrite an unrelated command. Existing project installations are not implicitly upgraded; use `doctor` to inspect them and keep unsupported migration explicit. No project dependency reinstall is required by the distribution-name change.

Start a fresh chosen coding surface after installation. Shared [Setup](../../setup/README.md) covers Codex CLI, Codex Desktop, Claude Desktop's Code tab and Claude Code, reviewer boundaries, TUI/browser routing, and the retained native trial. File placement and HTTP success do not establish native discovery, reviewer enforcement or browser rendering.

## Failed or withdrawn releases

A failed preparation cannot authorize upload; retain logs and choose a fresh output directory for retry. If upload response is ambiguous, inspect actual PyPI state/digests before retrying. Do not use skip-existing to hide conflicting bytes. PyPI versions/artifacts are immutable: do not rebuild and silently replace an approved release. Yanking requires a separate owner decision and does not undo installed project files. Preserve old distributions and evidence. Use the explicit reviewed project upgrade procedure and preserve existing adopter work. Project removal requires its own supported procedure.

## References

- [Matching GitHub release assets and public readback](../../release/github-assets.md)
- [PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
- [Creating a project through a pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
- [GitHub Actions packaging guide](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/)
- [Immutable artifact downloads](https://github.com/actions/download-artifact)
- [PyPA publisher and attestations](https://github.com/pypa/gh-action-pypi-publish)
