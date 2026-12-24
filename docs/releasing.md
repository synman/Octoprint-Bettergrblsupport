# Releasing Better Grbl Support (runbook)

For maintainers. How to cut a release candidate or a stable release so OctoPrint's Software Update offers it.

## How releases reach users

`get_update_information` in `octoprint_bettergrblsupport/__init__.py` sets three channels:

| Channel | Software Update reads | You publish |
|---|---|---|
| Stable | GitHub releases whose target is `master` | a release, not a pre-release, targeting `master` |
| Release Candidate | GitHub releases targeting `rc` or `master` | a pre-release targeting `rc` |
| Development | the newest commit on `devel` | a push to `devel` |

Software Update installs `https://github.com/synman/OctoPrint-Bettergrblsupport/archive/<tag>.zip`. So the tag name must equal the version in `pyproject.toml`, bare, with no `v`: `2.3.3`, `2.3.3rc6`.

## Before you start

- The operator's word for each push, tag and release.
- `git status` clean on `devel`.
- Repo-local `user.email` is the GitHub no-reply address. The isaac commit gate refuses any other address on a `synman` repo, at commit and at push:
  `git config user.email 1299716+synman@users.noreply.github.com`
- The Mac checkout must stay on `devel`. atom-octo runs this working tree over NFS, so switching branches changes the laser's code at once. Push branches by SHA instead of checking them out.

## Steps

1. Set the version in `pyproject.toml`: `version = "2.3.4rc1"` for an RC, `"2.3.4"` for stable. `setup.py` does not carry it.
2. Update the wizard: add or update the release notes in `templates/bettergrblsupport_wizard.jinja2`, and raise `self.wizardVersion` in `__init__.py` by 1. Users see the wizard again only when this number grows.
3. Update the README's "Changes in" section.
4. Run the suite and record the counts. It needs OctoPrint importable:
   ```bash
   PYTHONPATH=~/octoprint-rigs/venv20/lib/python3.12/site-packages \
     ~/.virtualenvs/main/bin/python3 -m pytest -q -p no:cacheprovider tests
   ```
   Expected at 2.3.4rc1: `705 passed, 12 skipped`. Any failure stops the release.
5. Commit on `devel` and note the full SHA.
6. Push by SHA:
   - RC: `<sha>:refs/heads/devel`, then `<sha>:refs/heads/rc`.
   - Stable: `<sha>:refs/heads/devel`, `<sha>:refs/heads/rc`, then `<sha>:refs/heads/master`. `master` must be an ancestor of `<sha>`, so the push is a fast-forward.
7. Publish. GitHub makes the tag on the target branch's tip.
   ```bash
   gh release create 2.3.4rc1 -R synman/Octoprint-Bettergrblsupport --target rc --prerelease --title 2.3.4rc1 --notes-file notes.md
   gh release create 2.3.4    -R synman/Octoprint-Bettergrblsupport --target master --latest --title 2.3.4 --notes-file notes.md
   ```
   Notes: grouped user-facing changes, then a `**Full Changelog**` compare link from the last release of the same channel. GitHub's generated notes list only merged pull requests, so write them by hand.
8. Stable only: update the plugins.octoprint.org listing if compatibility, screenshots or text changed. It is a pull request to `OctoPrint/plugins.octoprint.org`, base `gh-pages`, and needs the operator's word.

## Verify

- `git rev-parse <tag>^{commit}` equals the SHA from step 5.
- `gh release view <tag> -R synman/Octoprint-Bettergrblsupport --json isPrerelease,targetCommitish` shows the right channel.
- On a host on that channel, **Settings > Software Update > Check for updates** offers the new version. After install and restart, the Plugin Manager shows it.

## Failure branches

- **Push refused, "not a GitHub no-reply address":** a commit in the range has another email. If it is not yet pushed, rewrite it with the operator's word: `git rebase <last-pushed-sha> --exec 'git commit --amend --no-edit --reset-author'`. Never rewrite a commit that is already on GitHub.
- **Push refused, non-fast-forward:** `master` or `rc` holds a commit `devel` lacks. Stop and ask. Never force-push.
- **Software Update does not offer it:** check the tag equals the `pyproject.toml` version, and the release target matches the channel.

## Done

The tag and the target branch sit on the released SHA, the release page shows the right channel, and a host on that channel offered it. Record the release in the Better Grbl Support tracker.

## Keep this current

Update this runbook when `get_update_information`, the version location, the wizard mechanism or the commit gate changes.
