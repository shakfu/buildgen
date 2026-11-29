# TODO

## Critical

## High

- [x] Run the `doctor` check before `new`, `test`, and `render`, so a missing tool fails before any file is written rather than inside a generated build.

- [x] Print an install suggestion per tool and platform, without running it.

## Medium

- [ ] Add testing recipes: `cpp/catch2`, `cpp/gtest`

- [ ] Add gui recipes: `cpp/qt`, `c/gtk`

- [ ] Add mixed recipes: `cpp/pybind11-catch2` (extension + tests)

- [ ] Add Rust: `rust/executable`, `rust/lib`

- [x] Add Rust Python extensions: `py/maturin`, `py/maturin-flex` (was `rust/py-pyo3`)

- [ ] Add Go: `go/executable`, `go/lib`

- [ ] Derive the maturin `<N+1.0` cap from the bundled floor, not the resolved version (`common/versions.py:123`). Once PyPI's latest is 2.x, 1.x templates get `maturin>=2.x,<3.0`.

- [ ] Fix the lock workflow: `buildgen lock -o myext/buildgen.lock` fails before `new myext` creates the directory (`README.md:685`). Options: `new --lock PATH`, or `lock` creating parent directories. The lock's `recipe` field is never checked.

- [ ] `buildgen templates copy` overwrites customized templates (`templates/resolver.py`, `shutil.copy2`). Data loss. Apply `_write_policy` (`--force`) as `new` does.

- [ ] Makefile output depends on the host make: `Var.__str__` emits `define X =` or `define X` from `make -v` (`makefile/variables.py:53`). Pick one syntax or take the make version as input. `IVar` (`:::=`) needs GNU Make 4.4 and is not gated.

- [ ] CMake backend: set `POSITION_INDEPENDENT_CODE` on a static library linked into a shared one. The Makefile backend adds `-fPIC` globally. The transitive build test passes on x86-64 only because its static library has no absolute relocations.

- [ ] Makefile backend: a source file listed in two targets gets one object, compiled with both targets' per-target flags.

## Low

- [ ] `load_user_config` swallows malformed TOML (`common/config.py:74`). A typo drops the author identity. Warn on stderr.

- [ ] `cmd_test` keeps the first 500 characters of stderr (`cli/commands.py:345` and others). Failures are at the end. Keep the tail.

- [ ] `cmd_test` checks `args.name not in RECIPES` (`cli/commands.py:259`), so legacy names accepted by `new` are rejected.

- [ ] `required_tools` omits `make` for `python` and `maturin` (`common/toolchain.py`), but `cmd_test` builds them with `make`.

- [ ] README: say that Mako templates in `.buildgen/templates` and `$BUILDGEN_TEMPLATES` execute Python. `new x -o <cloned repo> --force` runs that repo's templates.

- [ ] `MakefileWriter` docstring claims atomic writes but writes in place (`makefile/generator.py:15`). Use a temp file and `os.replace`, or drop the claim.

- [ ] `add_target` rejects only byte-identical rules. Same name, different recipe passes; make warns "overriding recipe".

- [ ] Makefile backend hard-codes `.so` (`common/project.py`). macOS needs `.dylib`.

- [ ] CMake frontend Makefile emits a rule per executable. Targets named `test`, `clean`, `build`, or `install` collide with its own rules (`common/project.py`).

- [ ] Add `encoding=` to `write_text` calls (`cli/commands.py:202`, `533`, `896`; `skbuild/generator.py:218`). Windows defaults to the locale code page.

- [ ] Remove dead code: `MakefileGenerator._normalize_path`, `_normalize_paths`, `_write_filelist`.

- [ ] `.github/workflows/ci.yml`: the comment says drop `continue-on-error` once green, but it is already `false`. One of them is stale.

- [ ] `DependencyConfig.from_dict` parses only `>=`. `"Boost==1.70"` becomes a package named `Boost==1.70`; `"A>=1>=2"` raises an unpacking `ValueError`.

- [ ] Config checks: reject unknown keys inside targets, dependencies and profiles (only top-level keys are checked). Ship a JSON Schema file for editors.

## Design questions

- [ ] Scope the standalone Makefile backend. Options: drop it (CMake + frontend only); keep a documented subset that `validate()` enforces; or full parity with an end-to-end test matrix.

- [ ] `ProjectConfig` mixes CMake concepts (providers, `fetchcontent`, `cmake_variables`) with Makefile ones (`cc`/`cxx`). Add a backend-capability check to `validate()`.

- [ ] Reproducible generation by default: bundled version floors, with opt-in `--latest`. Resolved "latest" as the floor makes every project require the newest releases on day one.
