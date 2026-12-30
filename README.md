# Plugin store

Plugins for PPUC Colorizing DMD. The editor lists them under `Plugins -> Plugin Store...` and
installs them with one click.

Every release in the store was approved by the **review group** and built here from the approved
source, for Windows x64, Linux x64 and aarch64, and macOS arm64.

## Publishing a plugin

1. Tag the release in the plugin's own public repository.
2. Open a request with the form
   [Publish a plugin](https://github.com/PPUC/colorizing-plugins/issues/new?template=publish.yml):
   the repository, the tag, and the oldest editor API version the plugin works with.
3. The workflow checks the release and answers with what it found.
4. Someone of the review group reads the source and comments the line of the answer,
   `/approve <number>`. The number is the start of the commit's hash, so a moved tag needs a new
   approval. `/reject` turns the request down.
5. The workflow builds this commit against the editor's current plugin API, runs the plugin's
   tests, and puts the packages into the store. The editor shows them a few minutes later.

One approval is enough. **Every new release needs a new request and a new approval.** An id belongs
to the repository that published it first.

If a build fails for a reason that is not the plugin's (no runner, for example), someone with write
access presses `Re-run failed jobs` on the run's page; the approval still holds.

### What a plugin's repository needs

- `plugin.cfg` in the top folder, with `id` (letters and digits), `name`, `description`, `author`,
  `version`, and under `[libraries]` the file for each platform it supports: `windows.x64`,
  `linux.x64`, `linux.aarch64`, `macos.arm64`. It is built for the platforms named there. Raise
  `version` with every release.
- A license file.
- `CMakeLists.txt` in the top folder. The build gets `COLORIZINGDMD_DIR` (with
  `plugin-api/ColorizingDMDPlugin.h`) and `VPINBALL_DIR` (with `plugins/plugins/MsgPlugin.h`), uses
  Ninja, and makes the plugin's folder in one of two ways: as `<id>/` in the build folder, or with
  `cmake --install` as `<id>/` in the prefix. The folder holds `plugin.cfg` and the library.
- On Windows it is built with MinGW GCC (UCRT64). Its runtime is linked in statically.
- Tests are optional; those `ctest` finds have to pass.

To try the same build on your computer:
`tools/build_plugin.sh <plugin> <editor> <vpinball> <id> <output folder>`, with absolute paths.

## Withdrawing a plugin

Open an issue with the title `Withdraw plugin: <id>`. Who published the plugin first and the review
group can do that; it needs no approval. Who has the plugin installed keeps it.

## What to look for in a review

A plugin runs inside the editor with all rights of its user, and its build runs its own code too.
Read the source of the commit, for a new version the comparison the answer links to:

- What does it connect to, download, write or start, and does it say so?
- What does the build download (`FetchContent`, `ExternalProject`, submodules, scripts)? Something
  that is not pinned to a commit or a hash can change after the approval.
- Are there binaries in the repository that nobody can read?
- Does the license fit the editor's GPL-3.0?

## Setting up the repository

- **Public**, so that the editor reads it without an account, with issues on.
- `Settings -> Collaborators and teams`: the review group as a team with the role `Write`. Everybody
  with `Write`, `Maintain` or `Admin` can approve; nobody else needs a role.
- `Settings -> Actions -> General`: actions on. The workflow asks for the permissions it needs;
  `main` has to accept its pushes, so no rule there may demand pull requests from it.
- Optional: the variable `EDITOR_REF`, the branch, tag or commit of the editor the plugins are built
  with (default `main`).

The builds run in jobs that can write nothing and get no secrets. They use no caches, as a cache
would carry something from one plugin's build into another's: leave it that way.

Tests: `python3 tools/test_store.py`.
