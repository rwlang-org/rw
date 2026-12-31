# Dependencies from git, and rw.lock

## Context

With `rw.toml` (spec 105) and a namespace for each package (spec 106), a library
could be used from a directory, but it still had to be copied there by hand, and
nothing recorded which version was copied
([#306](https://github.com/rwlang-org/rw/issues/306)).

```sh
rwc add https://github.com/rwlang-org/example --tag v0.1.0
rwc remove example
rwc fetch               # download what rw.toml and rw.lock ask for
rwc fetch --locked      # the same, but fail if rw.lock would change (for CI)
```

```toml
[dependencies]
example = { git = "https://github.com/rwlang-org/example", tag = "v0.1.0" }
other = { git = "https://github.com/someone/other", rev = "<full commit id>" }
```

## Goals

- Add, change, and remove git dependencies from the command line.
- `rw.lock` records the commit and a hash of the contents. Everyone who builds the
  project uses the same files, also when a tag is moved.
- Builds never use the network.
- Fetching runs nothing from the repository.

## Non-Goals

- A central registry, and `rwc publish`.
- Version ranges, and a solver for them.
- Fetching C libraries for `extern "c"`.
- Checking who wrote a commit. `rw.lock` protects against changes after the first
  fetch, not against a repository that was bad to begin with.

## Commands

- `rwc add URL [--tag TAG | --rev COMMIT] [--name NAME]`. Without a version it takes
  the highest `X.Y.Z` or `vX.Y.Z` tag, or else the current commit. The name is the
  package's own, with `-` as `_`. Adding a name that exists replaces it. The rest of
  `rw.toml` is kept as it is written. If anything fails, `rw.toml` and `rw.lock`
  do not change.
- `rwc fetch` keeps the versions in `rw.lock`. An entry is resolved again only when
  its URL, tag, or rev in the manifest changes.
- `build`, `run`, `check`, `test`, and `watch` only read the cache. A missing
  package is an error that says to run `rwc fetch`.

## One version of each repository

- The version in the project's own `rw.toml` wins, also for the packages it depends on.
- Otherwise, all packages that need a repository must ask for the same version. If
  they do not, it is an error that says to choose one in the project's `rw.toml`.

Two copies would give two types with the same name that do not fit together.

Only the project's `rw.lock` is used. A dependency's own lock file is ignored.

## The lock file

```toml
version = 1

[[package]]
git = "https://github.com/rwlang-org/example"
tag = "v0.1.0"
commit = "…40 hex digits…"
hash = "sha256:…"
```

Packages are kept in `$XDG_CACHE_HOME/rw/packages` (default `~/.cache/rw/packages`),
one directory for each commit. The hash covers the names and contents of its files
and is checked on every build.

## Safety

- URLs are `https://`, `ssh://`, or `file://`. `http://` and git's command
  transports are refused, and so are URLs with a password or token, as they would
  end up in two committed files. Private repositories work through git's credential
  helpers or ssh keys.
- Tags and commits have to match a narrow pattern, so none can be read as an option
  of git.
- There is no checkout. Files are read from git's object store, so hooks, filters,
  submodules, and links of the repository have no effect.
- Only `.rw` files, `rw.toml`, and the license are kept, at most 4 MiB each and
  64 MiB in total. Unsafe file names are refused.
- A `path` dependency of a fetched package has to stay inside that package.

A program still runs with all the rights of its user, including the code of its
dependencies.

## Implementation

- `rwc/lockfile.py` (new): the lock file, the cache, and the hash.
- `rwc/packages.py` (new): the commands and all calls of `git`.
- `rwc/manifest.py`: reads `git` dependencies. `load_package` gets their directories
  from a function: the cache for builds, a download for `rwc fetch`.

## Tests

`tests/test_packages.py` uses local repositories: offline builds, moved tags, changed
files, conflicting versions, failures half way, refused URLs, and links and filters.
