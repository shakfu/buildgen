"""Project configuration for cross-generator build file generation.

Define a project once, generate both Makefile and CMakeLists.txt.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from buildgen.common import versions
from buildgen.common.utils import PathLike


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _is_scalar_map(value: Any) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and (isinstance(v, str) or _is_number(v))
        for k, v in value.items()
    )


# (predicate, description) per kind of field. YAML reads `version: 1.0` as a
# float, so version-like fields accept numbers and from_dict converts them.
_Kind = tuple[Any, str]
_STR: _Kind = (lambda v: isinstance(v, str), "a string")
_OPT_STR: _Kind = (lambda v: v is None or isinstance(v, str), "a string or null")
_VERSION: _Kind = (lambda v: isinstance(v, str) or _is_number(v), "a version string")
_OPT_VERSION: _Kind = (lambda v: v is None or _VERSION[0](v), "a version string")
_STANDARD: _Kind = (
    lambda v: (
        v is None
        or (isinstance(v, int) and not isinstance(v, bool))
        or (isinstance(v, str) and v.isdigit())
    ),
    "an integer",
)
_BOOL: _Kind = (lambda v: isinstance(v, bool), "true or false")
_STR_LIST: _Kind = (_is_str_list, "a list of strings")
_SCALAR_MAP: _Kind = (_is_scalar_map, "a mapping of names to strings")

_TARGET_FIELDS: dict[str, _Kind] = {
    "name": _STR,
    "type": _STR,
    "sources": _STR_LIST,
    "include_dirs": _STR_LIST,
    "link_libraries": _STR_LIST,
    "compile_definitions": _STR_LIST,
    "compile_options": _STR_LIST,
    "link_options": _STR_LIST,
    "install": _BOOL,
}
_DEPENDENCY_FIELDS: dict[str, _Kind] = {
    "name": _STR,
    "version": _OPT_VERSION,
    "required": _BOOL,
    "components": _STR_LIST,
    "git_repository": _OPT_STR,
    "git_tag": _OPT_VERSION,
    "url": _OPT_STR,
    "provider": _OPT_STR,
}
_PROFILE_FIELDS: dict[str, _Kind] = {
    "cc": _OPT_STR,
    "cxx": _OPT_STR,
    "compile_options": _STR_LIST,
    "link_options": _STR_LIST,
    "cmake_variables": _SCALAR_MAP,
    "toolchain_file": _OPT_STR,
}
# Scalar and list fields only; targets, dependencies, and profiles are checked
# item by item.
_PROJECT_FIELDS: dict[str, _Kind] = {
    "name": _STR,
    "version": _VERSION,
    "description": _STR,
    "languages": _STR_LIST,
    "cxx_standard": _STANDARD,
    "c_standard": _STANDARD,
    "cc": _STR,
    "cxx": _STR,
    "include_dirs": _STR_LIST,
    "link_dirs": _STR_LIST,
    "compile_definitions": _STR_LIST,
    "compile_options": _STR_LIST,
    "link_options": _STR_LIST,
    "variables": _SCALAR_MAP,
    "cmake_minimum_version": _VERSION,
    "install_prefix": _OPT_STR,
    "profile": _OPT_STR,
}

# Top-level keys from_dict reads. A key outside this set is a typo or a stale
# field, and validate() reports it rather than dropping it silently.
CONFIG_KEYS = frozenset({*_PROJECT_FIELDS, "targets", "dependencies", "profiles"})


def _field_errors(data: dict, fields: dict[str, _Kind], path: str) -> list[str]:
    errors = [
        f"{path}{key} must be {kind}"
        for key, (ok, kind) in fields.items()
        if key in data and not ok(data[key])
    ]
    if "name" in fields and "name" not in data:
        errors.insert(0, f"{path}name is required")
    return errors


def _items_errors(
    data: dict,
    key: str,
    fields: dict[str, _Kind],
    allow: tuple[type, ...] = (),
    shape: str = "a mapping",
) -> list[str]:
    """Errors for a list of mappings at *key*; *allow* types pass unchecked."""
    items = data.get(key, [])
    if not isinstance(items, list):
        return [f"{key} must be a list"]
    errors: list[str] = []
    for index, item in enumerate(items):
        if isinstance(item, dict):
            errors.extend(_field_errors(item, fields, f"{key}[{index}]."))
        elif not isinstance(item, allow):
            errors.append(f"{key}[{index}] must be {shape}")
    return errors


def config_type_errors(data: Any) -> list[str]:
    """Return errors for values of the wrong type in raw config *data*.

    from_dict runs this first, so a wrong type is reported by its path instead
    of failing later as an AttributeError.
    """
    if not isinstance(data, dict):
        return ["configuration must be a mapping"]
    errors = _field_errors(data, _PROJECT_FIELDS, "")
    errors += _items_errors(data, "targets", _TARGET_FIELDS, allow=(TargetConfig,))
    errors += _items_errors(
        data, "dependencies", _DEPENDENCY_FIELDS, (str,), "a string or a mapping"
    )
    profiles = data.get("profiles", {})
    if not isinstance(profiles, dict):
        errors.append("profiles must be a mapping")
    else:
        for name, profile in profiles.items():
            if isinstance(profile, dict):
                errors += _field_errors(profile, _PROFILE_FIELDS, f"profiles.{name}.")
            else:
                errors.append(f"profiles.{name} must be a mapping")
    return errors


# Source extensions that decide which compiler drives a translation unit.
# Anything not listed here is left to make's implicit rules.
C_SOURCE_EXTENSIONS = frozenset({".c"})
CXX_SOURCE_EXTENSIONS = frozenset({".cpp", ".cc", ".cxx", ".c++", ".cp"})


def _opt_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _link_flag(name: str, *, lower: bool = False) -> str:
    """Normalize a library name into a linker flag.

    Names that are already flags (``-lfoo``, ``-Wl,...``) pass through, and
    CMake-style namespaced targets are reduced to their final component so a
    dependency written as ``fmt::fmt`` links as ``-lfmt`` rather than the
    nonsensical ``-lfmt::fmt``.
    """
    if name.startswith("-"):
        return name
    if "::" in name:
        name = name.rsplit("::", 1)[-1]
    return f"-l{name.lower() if lower else name}"


@dataclass
class TargetConfig:
    """Configuration for a build target (executable or library)."""

    name: str
    sources: list[str] = field(default_factory=list)
    target_type: str = "executable"  # executable, static, shared, object, interface
    include_dirs: list[str] = field(default_factory=list)
    link_libraries: list[str] = field(default_factory=list)
    compile_definitions: list[str] = field(default_factory=list)
    compile_options: list[str] = field(default_factory=list)
    link_options: list[str] = field(default_factory=list)
    install: bool = False

    def __post_init__(self) -> None:
        # Lowercased once so validation and both generators read one spelling.
        if isinstance(self.target_type, str):
            self.target_type = self.target_type.lower()

    @classmethod
    def from_dict(cls, data: dict) -> "TargetConfig":
        """Create TargetConfig from dictionary."""
        return cls(
            name=data["name"],
            sources=data.get("sources", []),
            target_type=data.get("type", "executable"),
            include_dirs=data.get("include_dirs", []),
            link_libraries=data.get("link_libraries", []),
            compile_definitions=data.get("compile_definitions", []),
            compile_options=data.get("compile_options", []),
            link_options=data.get("link_options", []),
            install=data.get("install", False),
        )


@dataclass
class DependencyConfig:
    """Configuration for an external dependency."""

    name: str
    version: str | None = None
    required: bool = True
    components: list[str] = field(default_factory=list)
    # For FetchContent/git dependencies
    git_repository: str | None = None
    git_tag: str | None = None
    url: str | None = None
    provider: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "DependencyConfig":
        """Create DependencyConfig from dictionary."""
        if isinstance(data, str):
            # Simple string format: "OpenSSL" or "Boost>=1.70"
            if ">=" in data:
                name, version = data.split(">=")
                return cls(name=name.strip(), version=version.strip())
            return cls(name=data)
        return cls(
            name=data["name"],
            version=_opt_str(data.get("version")),
            required=data.get("required", True),
            components=data.get("components", []),
            git_repository=data.get("git_repository"),
            git_tag=_opt_str(data.get("git_tag")),
            url=data.get("url"),
            provider=data.get("provider"),
        )

    def resolved_provider(self) -> str:
        """Provider to use, inferring one when the config omits it.

        A dependency carrying a git repository or an archive URL is a source
        build; anything else is looked up with find_package.
        """
        if self.provider:
            return self.provider
        return "fetchcontent" if (self.git_repository or self.url) else "system"


@dataclass
class ToolchainProfile:
    """Named compiler and cross-compilation settings."""

    cc: str | None = None
    cxx: str | None = None
    compile_options: list[str] = field(default_factory=list)
    link_options: list[str] = field(default_factory=list)
    cmake_variables: dict[str, str] = field(default_factory=dict)
    toolchain_file: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ToolchainProfile":
        """Create ToolchainProfile from dictionary."""
        return cls(
            cc=data.get("cc"),
            cxx=data.get("cxx"),
            compile_options=data.get("compile_options", []),
            link_options=data.get("link_options", []),
            cmake_variables={
                k: str(v) for k, v in data.get("cmake_variables", {}).items()
            },
            toolchain_file=data.get("toolchain_file"),
        )


@dataclass
class ProjectConfig:
    """Project configuration that can generate both Makefile and CMakeLists.txt."""

    name: str
    version: str = "1.0.0"
    description: str = ""
    languages: list[str] = field(default_factory=lambda: ["CXX"])

    # Build settings
    cxx_standard: int | None = None
    c_standard: int | None = None

    # Compilers (primarily for Makefile)
    cc: str = "gcc"
    cxx: str = "g++"

    # Global settings
    include_dirs: list[str] = field(default_factory=list)
    link_dirs: list[str] = field(default_factory=list)
    compile_definitions: list[str] = field(default_factory=list)
    compile_options: list[str] = field(default_factory=list)
    link_options: list[str] = field(default_factory=list)

    # Targets
    targets: list[TargetConfig] = field(default_factory=list)

    # Dependencies
    dependencies: list[DependencyConfig] = field(default_factory=list)

    # Variables (key-value pairs)
    variables: dict[str, str] = field(default_factory=dict)

    # CMake-specific
    cmake_minimum_version: str = "3.16"

    # Install settings
    install_prefix: str | None = None
    profiles: dict[str, ToolchainProfile] = field(default_factory=dict)
    profile: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "ProjectConfig":
        """Create ProjectConfig from dictionary.

        Raises:
            ValueError: If a value has the wrong type (see config_type_errors).
        """
        errors = config_type_errors(data)
        if errors:
            raise ValueError("Invalid project configuration: " + "; ".join(errors))
        targets = [
            TargetConfig.from_dict(t) if isinstance(t, dict) else t
            for t in data.get("targets", [])
        ]
        dependencies = [
            DependencyConfig.from_dict(d) for d in data.get("dependencies", [])
        ]
        profiles = {
            name: ToolchainProfile.from_dict(value)
            for name, value in data.get("profiles", {}).items()
        }

        return cls(
            name=data["name"],
            version=str(data.get("version", "1.0.0")),
            description=data.get("description", ""),
            languages=data.get("languages", ["CXX"]),
            cxx_standard=_opt_int(data.get("cxx_standard")),
            c_standard=_opt_int(data.get("c_standard")),
            cc=data.get("cc", "gcc"),
            cxx=data.get("cxx", "g++"),
            include_dirs=data.get("include_dirs", []),
            link_dirs=data.get("link_dirs", []),
            compile_definitions=data.get("compile_definitions", []),
            compile_options=data.get("compile_options", []),
            link_options=data.get("link_options", []),
            targets=targets,
            dependencies=dependencies,
            variables={k: str(v) for k, v in data.get("variables", {}).items()},
            cmake_minimum_version=str(data.get("cmake_minimum_version", "3.16")),
            install_prefix=data.get("install_prefix"),
            profiles=profiles,
            profile=data.get("profile"),
        )

    def _active_profile(self) -> ToolchainProfile | None:
        """Profile named by ``profile``, or None when none is selected."""
        if not self.profile:
            return None
        if self.profile not in self.profiles:
            raise ValueError(f"unknown profile: {self.profile}")
        return self.profiles[self.profile]

    @staticmethod
    def _profile_cache_variables(profile: ToolchainProfile | None) -> dict[str, str]:
        """CMake cache entries implied by a toolchain profile.

        Compilers and the toolchain file are written last so a profile cannot
        contradict itself through ``cmake_variables``.
        """
        if profile is None:
            return {}
        cache = dict(profile.cmake_variables)
        if profile.cc:
            cache["CMAKE_C_COMPILER"] = profile.cc
        if profile.cxx:
            cache["CMAKE_CXX_COMPILER"] = profile.cxx
        if profile.toolchain_file:
            cache["CMAKE_TOOLCHAIN_FILE"] = profile.toolchain_file
        return cache

    def validate(self, source: dict[str, Any] | None = None) -> list[str]:
        """Return structural and semantic configuration errors."""
        errors: list[str] = []
        if not self.name or not self.name.isidentifier():
            errors.append("name must be a valid identifier")
        if not self.languages:
            errors.append("languages must not be empty")
        valid_types = {"executable", "static", "shared", "object", "interface"}
        names: set[str] = set()
        for index, target in enumerate(self.targets):
            if not target.name:
                errors.append(f"targets[{index}].name is required")
            if target.name in names:
                errors.append(f"duplicate target name: {target.name}")
            names.add(target.name)
            if target.target_type not in valid_types:
                errors.append(f"targets[{index}].type is invalid: {target.target_type}")
        valid_providers = {None, "system", "cmake", "fetchcontent"}
        for index, dep in enumerate(self.dependencies):
            provider = dep.provider
            if provider not in valid_providers:
                errors.append(f"dependencies[{index}].provider is invalid: {provider}")
            if provider == "fetchcontent" and not (dep.git_repository or dep.url):
                errors.append(
                    f"dependencies[{index}] fetchcontent needs git_repository or url"
                )
            if provider in ("system", "cmake") and (dep.git_repository or dep.url):
                errors.append(
                    f"dependencies[{index}] {provider} cannot use git_repository or url"
                )
        if self.profile and self.profile not in self.profiles:
            errors.append(f"unknown profile: {self.profile}")
        if source is not None:
            unknown = sorted(set(source) - CONFIG_KEYS)
            errors.extend(f"unknown key: {key}" for key in unknown)
        return errors

    @classmethod
    def from_json(cls, path: PathLike) -> "ProjectConfig":
        """Load ProjectConfig from JSON file."""
        with Path(path).open(encoding="utf-8") as f:
            data = json.load(f)
        return cls.from_dict(data)

    @classmethod
    def from_yaml(cls, path: PathLike) -> "ProjectConfig":
        """Load ProjectConfig from YAML file.

        Requires pyyaml to be installed.
        """
        try:
            import yaml
        except ImportError:
            raise ImportError(
                "pyyaml is required for YAML support. Install with: pip install pyyaml"
            ) from None

        with Path(path).open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return cls.from_dict(data)

    @classmethod
    def load(cls, path: PathLike) -> "ProjectConfig":
        """Load ProjectConfig from file, detecting format by extension."""
        path = Path(path)
        ext = path.suffix.lower()

        if ext == ".json":
            return cls.from_json(path)
        if ext in (".yaml", ".yml"):
            return cls.from_yaml(path)
        # Try JSON first, then YAML
        try:
            return cls.from_json(path)
        except json.JSONDecodeError:
            return cls.from_yaml(path)

    def to_dict(self) -> dict:
        """Convert ProjectConfig to dictionary."""
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "languages": self.languages,
            "cxx_standard": self.cxx_standard,
            "c_standard": self.c_standard,
            "cc": self.cc,
            "cxx": self.cxx,
            "include_dirs": self.include_dirs,
            "link_dirs": self.link_dirs,
            "compile_definitions": self.compile_definitions,
            "compile_options": self.compile_options,
            "link_options": self.link_options,
            "targets": [
                {
                    "name": t.name,
                    "type": t.target_type,
                    "sources": t.sources,
                    "include_dirs": t.include_dirs,
                    "link_libraries": t.link_libraries,
                    "compile_definitions": t.compile_definitions,
                    "compile_options": t.compile_options,
                    "link_options": t.link_options,
                    "install": t.install,
                }
                for t in self.targets
            ],
            "dependencies": [
                {
                    "name": d.name,
                    "version": d.version,
                    "required": d.required,
                    "components": d.components,
                    "git_repository": d.git_repository,
                    "git_tag": d.git_tag,
                    "url": d.url,
                    "provider": d.provider,
                }
                for d in self.dependencies
            ],
            "variables": self.variables,
            "cmake_minimum_version": self.cmake_minimum_version,
            "install_prefix": self.install_prefix,
            "profiles": {
                name: {
                    "cc": profile.cc,
                    "cxx": profile.cxx,
                    "compile_options": profile.compile_options,
                    "link_options": profile.link_options,
                    "cmake_variables": profile.cmake_variables,
                    "toolchain_file": profile.toolchain_file,
                }
                for name, profile in self.profiles.items()
            },
            "profile": self.profile,
        }

    def to_json(self, path: PathLike, indent: int = 2) -> None:
        """Save ProjectConfig to JSON file."""
        with Path(path).open("w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=indent)

    def to_yaml(self, path: PathLike) -> None:
        """Save ProjectConfig to YAML file.

        Requires pyyaml to be installed.
        """
        try:
            import yaml
        except ImportError:
            raise ImportError(
                "pyyaml is required for YAML support. Install with: pip install pyyaml"
            ) from None

        with Path(path).open("w", encoding="utf-8") as f:
            yaml.dump(self.to_dict(), f, default_flow_style=False, sort_keys=False)

    def _source_extensions(self) -> tuple[list[str], list[str]]:
        """Return the (C, C++) source extensions actually used by targets."""
        extensions = {Path(src).suffix for t in self.targets for src in t.sources}
        c_exts = sorted(extensions & C_SOURCE_EXTENSIONS)
        cxx_exts = sorted(extensions & CXX_SOURCE_EXTENSIONS)
        return c_exts, cxx_exts

    @staticmethod
    def _emitted_target_name(target: TargetConfig) -> str:
        """Name of the file a target produces (libraries gain lib/.a/.so)."""
        if target.target_type == "static":
            return f"lib{target.name}.a"
        if target.target_type == "shared":
            return f"lib{target.name}.so"
        return target.name

    @staticmethod
    def _objects(target: TargetConfig) -> list[str]:
        """Object files compiled from *target*'s sources."""
        return [src.rsplit(".", 1)[0] + ".o" for src in target.sources]

    @staticmethod
    def _is_c_only(targets: list[TargetConfig]) -> bool:
        """True when every source in *targets* is C."""
        suffixes = {Path(src).suffix for t in targets for src in t.sources}
        return bool(suffixes) and suffixes <= C_SOURCE_EXTENSIONS

    def _linked_libraries(self, target: TargetConfig) -> list[TargetConfig]:
        """Project libraries of any kind *target* links, transitively, in link order.

        Each library precedes the libraries it depends on, as a static link
        requires. Raises ValueError on a link cycle.
        """
        libraries = {t.name: t for t in self.targets if t.target_type != "executable"}
        order: list[TargetConfig] = []
        done: set[str] = set()
        visiting = {target.name}

        def visit(node: TargetConfig) -> None:
            for name in node.link_libraries:
                dep = libraries.get(name)
                if dep is None or name in done:
                    continue
                if name in visiting:
                    raise ValueError(f"link cycle through target {name}")
                visiting.add(name)
                visit(dep)
                visiting.discard(name)
                done.add(name)
                order.append(dep)

        visit(target)
        return order[::-1]

    def generate_makefile(self, output_path: PathLike = "Makefile") -> None:
        """Generate Makefile from project configuration."""
        from buildgen.makefile.generator import (
            MakefileGenerator,
            rule_path,
            shell_path,
        )

        def inputs(paths: list[str]) -> str:
            """``$^``, or the quoted paths when a space would split one."""
            if all(shell_path(p) == p for p in paths):
                return "$^"
            return " ".join(shell_path(p) for p in paths)

        gen = MakefileGenerator(output_path)
        active = self._active_profile()
        gen.cxx = active.cxx if active and active.cxx else self.cxx

        c_exts, cxx_exts = self._source_extensions()
        declared_c = "C" in {lang.upper() for lang in self.languages}
        has_c = bool(c_exts) or declared_c
        if has_c:
            gen.cc = active.cc if active and active.cc else self.cc

        # Objects are produced by one global pattern rule, so if any target is a
        # shared library every object has to be position-independent.
        needs_pic = any(t.target_type.lower() == "shared" for t in self.targets)

        def add_compile_flags(*flags: str) -> None:
            """Add flags to every compiler in play."""
            gen.add_cxxflags(*flags)
            if has_c:
                gen.add_cflags(*flags)

        # Variables
        for key, value in self.variables.items():
            gen.add_variable(key, value)

        # Global settings
        if self.include_dirs:
            gen.add_include_dirs(*self.include_dirs)
        if self.link_dirs:
            gen.add_link_dirs(*self.link_dirs)
        compile_options = self.compile_options + (
            active.compile_options if active else []
        )
        link_options = self.link_options + (active.link_options if active else [])
        if compile_options:
            add_compile_flags(*compile_options)
        if link_options:
            gen.add_ldflags(*link_options)

        # Language standards
        if self.cxx_standard:
            gen.add_cxxflags(f"-std=c++{self.cxx_standard}")
        if self.c_standard and has_c:
            gen.add_cflags(f"-std=c{self.c_standard}")

        if needs_pic:
            add_compile_flags("-fPIC")

        # Compile definitions
        for defn in self.compile_definitions:
            add_compile_flags(f"-D{defn}")

        # Dependencies (as libraries to link)
        for dep in self.dependencies:
            if dep.name.lower() == "threads":
                gen.add_ldlibs("-lpthread")
            elif (provider := dep.resolved_provider()) in ("system", "cmake"):
                gen.add_ldlibs(_link_flag(dep.name, lower=True))
            elif provider != "fetchcontent":
                # fetchcontent is built by CMake and has no -l flag to add here;
                # anything else is a provider this generator cannot honour.
                raise ValueError(f"dependency {dep.name}: unknown provider {provider}")

        # Targets. The "all" aggregate is declared before the targets it
        # depends on, because the generator preserves declaration order and
        # make takes the first target in the file as the default goal.
        clean_files: list[str] = []
        phony_targets = ["all", "clean"]

        # An object library builds only its objects; an interface library
        # builds nothing.
        all_targets: list[str] = []
        for t in self.targets:
            if t.target_type == "object":
                all_targets.extend(map(rule_path, self._objects(t)))
            elif t.target_type != "interface":
                all_targets.append(rule_path(self._emitted_target_name(t)))
        if all_targets:
            gen.add_target("all", deps=all_targets)
        else:
            gen.add_target("all", "@:")

        for target in self.targets:
            # CMake does not compile an interface library's sources either.
            if target.target_type == "interface":
                continue
            linked = self._linked_libraries(target)
            scope = (target, *linked)

            # Library include dirs and definitions are PUBLIC (INTERFACE for an
            # interface library) in the CMake output, so targets linking a
            # library compile with them too.
            compile_flags = [
                *(f"-I{shell_path(d)}" for t in scope for d in t.include_dirs),
                *(f"-D{d}" for t in scope for d in t.compile_definitions),
                *target.compile_options,
            ]

            # Per-object variables, not per-target ones: make would pass a
            # target's variables on to every prerequisite, libraries included.
            objects = self._objects(target)
            clean_files.extend(map(shell_path, objects))
            if compile_flags:
                for src, obj in zip(target.sources, objects, strict=True):
                    is_c = Path(src).suffix in C_SOURCE_EXTENSIONS
                    key = "CFLAGS" if is_c else "CXXFLAGS"
                    gen.add_target_variable(
                        rule_path(obj), key, " ".join(compile_flags)
                    )
            if target.target_type == "object":
                continue

            # A C-only link uses the C driver; C++ anywhere in the target or
            # the libraries it links needs the C++ driver's standard library.
            if has_c and self._is_c_only(list(scope)):
                driver, flags = "$(CC)", "$(CFLAGS)"
            else:
                driver, flags = "$(CXX)", "$(CXXFLAGS)"

            # Project libraries are prerequisites: make builds them first and
            # $^ links them by path. Their external libraries follow them. As
            # in CMake, an object library's objects go only into targets that
            # link it directly.
            by_name = {t.name: t for t in linked}
            direct_objects = [
                obj
                for lib in dict.fromkeys(target.link_libraries)
                if lib in by_name and by_name[lib].target_type == "object"
                for obj in self._objects(by_name[lib])
            ]
            archives = [
                self._emitted_target_name(t)
                for t in linked
                if t.target_type in ("static", "shared")
            ]
            prereqs = objects + direct_objects + archives
            internal = {t.name for t in linked}
            link_libs = [
                _link_flag(lib)
                for t in scope
                for lib in t.link_libraries
                if lib not in internal
            ]
            link_opts = list(target.link_options)
            if any(t.target_type == "shared" for t in linked):
                link_opts.append(shell_path("-Wl,-rpath,$(CURDIR)"))
            link_tail = " ".join(
                [
                    f"-o $@ {inputs(prereqs)} $(LDFLAGS)",
                    *link_opts,
                    "$(LDLIBS)",
                    *link_libs,
                ]
            )

            name = self._emitted_target_name(target)
            if target.target_type == "executable":
                recipe = f"{driver} {flags} {link_tail}"
            elif target.target_type == "static":
                prereqs = objects + direct_objects
                recipe = f"$(AR) rcs $@ {inputs(prereqs)}"
            elif target.target_type == "shared":
                recipe = f"{driver} -shared {link_tail}"
            else:
                raise ValueError(
                    f"target {target.name}: unknown type {target.target_type}"
                )
            gen.add_target(rule_path(name), recipe, deps=[*map(rule_path, prereqs)])
            clean_files.append(shell_path(name))

        # Pattern rules, one per source extension actually used. Quote the
        # automatic variables only when a source path needs it.
        spaced = any(shell_path(s) != s for t in self.targets for s in t.sources)
        io = '-c "$<" -o "$@"' if spaced else "-c $< -o $@"
        for ext in cxx_exts:
            gen.add_pattern_rule("%.o", f"%{ext}", f"$(CXX) $(CXXFLAGS) {io}")
        for ext in c_exts:
            gen.add_pattern_rule("%.o", f"%{ext}", f"$(CC) $(CFLAGS) {io}")
        if not c_exts and not cxx_exts:
            gen.add_pattern_rule("%.o", "%.cpp", f"$(CXX) $(CXXFLAGS) {io}")

        gen.add_phony(*phony_targets)
        gen.add_clean(*clean_files)

        gen.generate()

    def generate_cmake(self, output_path: PathLike = "CMakeLists.txt") -> None:
        """Generate CMakeLists.txt from project configuration."""
        from buildgen.cmake.generator import CMakeListsGenerator

        gen = CMakeListsGenerator(output_path)
        active = self._active_profile()

        # Project setup
        gen.set_cmake_version(self.cmake_minimum_version)
        gen.set_project(
            self.name,
            version=self.version,
            description=self.description,
            languages=self.languages,
        )

        if self.cxx_standard:
            gen.set_cxx_standard(self.cxx_standard)
        if self.c_standard:
            gen.set_c_standard(self.c_standard)

        # Variables
        for key, value in self.variables.items():
            gen.add_variable(key, value)
        for key, value in self._profile_cache_variables(active).items():
            gen.add_cache_variable(key, value, before_project=True)

        # Global settings
        if self.include_dirs:
            gen.add_include_dirs(*self.include_dirs)
        if self.link_dirs:
            gen.add_link_dirs(*self.link_dirs)
        compile_options = self.compile_options + (
            active.compile_options if active else []
        )
        link_options = self.link_options + (active.link_options if active else [])
        if compile_options:
            gen.add_cxxflags(*compile_options)
        if link_options:
            gen.add_ldflags(*link_options)

        # Dependencies
        for dep in self.dependencies:
            provider = dep.resolved_provider()
            if provider == "fetchcontent":
                if dep.git_repository:
                    gen.add_fetchcontent(
                        dep.name,
                        git_repository=dep.git_repository,
                        git_tag=dep.git_tag,
                    )
                elif dep.url:
                    gen.add_fetchcontent(dep.name, url=dep.url)
                else:
                    raise ValueError(
                        f"dependency {dep.name}: fetchcontent needs git_repository or url"
                    )
            elif provider in ("system", "cmake"):
                gen.add_find_package(
                    dep.name,
                    version=dep.version,
                    required=dep.required,
                    components=dep.components or None,
                )
            else:
                raise ValueError(f"dependency {dep.name}: unknown provider {provider}")

        # Targets
        install_targets = []
        for target in self.targets:
            # Compile definitions for this target
            definitions = self.compile_definitions + target.compile_definitions
            options = target.compile_options

            if target.target_type == "executable":
                gen.add_executable(
                    target.name,
                    target.sources,
                    include_dirs=target.include_dirs or None,
                    link_libraries=target.link_libraries or None,
                    compile_definitions=definitions or None,
                    compile_options=options or None,
                    link_options=target.link_options or None,
                )
            else:
                lib_type = target.target_type.upper()
                if lib_type not in ("STATIC", "SHARED", "OBJECT", "INTERFACE"):
                    lib_type = "STATIC"
                gen.add_library(
                    target.name,
                    target.sources,
                    lib_type=lib_type,
                    include_dirs=target.include_dirs or None,
                    link_libraries=target.link_libraries or None,
                    compile_definitions=definitions or None,
                    compile_options=options or None,
                    link_options=target.link_options or None,
                )

            if target.install:
                install_targets.append(target.name)

        # Install
        if install_targets:
            gen.add_install_target(*install_targets)

        gen.generate()

    def generate_cmake_presets(
        self, output_path: PathLike = "CMakePresets.json", build_dir: str = "build"
    ) -> None:
        """Generate standard Debug and Release CMake presets."""
        presets: list[dict[str, Any]] = []
        profile_cache = self._profile_cache_variables(self._active_profile())
        for name, build_type in (("debug", "Debug"), ("release", "Release")):
            cache: dict[str, str] = {
                "CMAKE_BUILD_TYPE": build_type,
                "CMAKE_EXPORT_COMPILE_COMMANDS": "ON",
                **profile_cache,
            }
            preset = {
                "name": name,
                "displayName": f"{build_type} build",
                "generator": "Unix Makefiles",
                "binaryDir": f"${{sourceDir}}/{build_dir}/{name}",
                "cacheVariables": cache,
            }
            presets.append(preset)
        data = {
            "version": versions.PRESETS_SCHEMA_VERSION,
            "configurePresets": presets,
            "buildPresets": [
                {"name": name, "configurePreset": name} for name in ("debug", "release")
            ],
            "testPresets": [
                {
                    "name": name,
                    "configurePreset": name,
                    "output": {"outputOnFailure": True},
                }
                for name in ("debug", "release")
            ],
        }
        Path(output_path).write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8"
        )

    def generate_all(
        self,
        makefile_path: PathLike = "Makefile",
        cmake_path: PathLike = "CMakeLists.txt",
    ) -> None:
        """Generate both Makefile and CMakeLists.txt."""
        self.generate_makefile(makefile_path)
        self.generate_cmake(cmake_path)

    def generate_cmake_with_frontend(
        self,
        makefile_path: PathLike = "Makefile",
        cmake_path: PathLike = "CMakeLists.txt",
        build_dir: str = "build",
        build_type: str = "Release",
    ) -> None:
        """Generate CMakeLists.txt with a Makefile frontend.

        This generates:
        - CMakeLists.txt: The actual build system
        - Makefile: A convenience wrapper that calls cmake commands

        The Makefile provides targets like:
        - all/build: Configure and build
        - clean: Remove build directory
        - install: Install the project
        - test: Run tests (if ctest available)
        - rebuild: Clean and build
        - configure: Just run cmake configure
        """
        # Generate the CMakeLists.txt
        self.generate_cmake(cmake_path)

        # Generate the frontend Makefile
        self._generate_cmake_frontend_makefile(makefile_path, build_dir, build_type)

    def _generate_cmake_frontend_makefile(
        self,
        output_path: PathLike,
        build_dir: str = "build",
        build_type: str = "Release",
    ) -> None:
        """Generate a Makefile that wraps cmake commands."""
        # Determine targets for build
        exe_targets = [t.name for t in self.targets if t.target_type == "executable"]
        has_install = any(t.install for t in self.targets)

        lines = [
            "# Makefile frontend for CMake build",
            f"# Generated by buildgen for project: {self.name}",
            "#",
            "# This Makefile wraps cmake commands for convenience.",
            "# The actual build logic is in CMakeLists.txt",
            "",
            f"BUILD_DIR ?= {build_dir}",
            f"BUILD_TYPE ?= {build_type}",
            "CMAKE ?= cmake",
            "CMAKE_FLAGS ?=",
            "",
            ".PHONY: all build configure clean rebuild install test help",
            "",
            "# Default target",
            "all: build",
            "",
            "# Configure the build",
            "configure:",
            "\t@mkdir -p $(BUILD_DIR)",
            "\t$(CMAKE) -S . -B $(BUILD_DIR) -DCMAKE_BUILD_TYPE=$(BUILD_TYPE) $(CMAKE_FLAGS)",
            "",
            "# Build the project",
            "build: configure",
            "\t$(CMAKE) --build $(BUILD_DIR) --config $(BUILD_TYPE)",
            "",
        ]

        # Add target-specific build commands
        for target in exe_targets:
            lines.extend(
                [
                    f"# Build specific target: {target}",
                    f"{target}: configure",
                    f"\t$(CMAKE) --build $(BUILD_DIR) --config $(BUILD_TYPE) --target {target}",
                    "",
                ]
            )

        lines.extend(
            [
                "# Clean build directory",
                "clean:",
                "\t@rm -rf $(BUILD_DIR)",
                "",
                "# Rebuild from scratch",
                "rebuild: clean build",
                "",
            ]
        )

        if has_install:
            lines.extend(
                [
                    "# Install the project",
                    "install: build",
                    "\t$(CMAKE) --install $(BUILD_DIR)",
                    "",
                ]
            )

        lines.extend(
            [
                "# Run tests (requires ctest)",
                "test: build",
                "\t@cd $(BUILD_DIR) && ctest --output-on-failure",
                "",
                "# Show help",
                "help:",
                '\t@echo "Available targets:"',
                '\t@echo "  all/build  - Configure and build the project"',
                '\t@echo "  configure  - Run cmake configure only"',
                '\t@echo "  clean      - Remove build directory"',
                '\t@echo "  rebuild    - Clean and rebuild"',
            ]
        )

        if has_install:
            lines.append('\t@echo "  install    - Install the project"')

        lines.extend(
            [
                '\t@echo "  test       - Run tests"',
                '\t@echo ""',
                '\t@echo "Variables:"',
                '\t@echo "  BUILD_DIR=$(BUILD_DIR)"',
                '\t@echo "  BUILD_TYPE=$(BUILD_TYPE)"',
                '\t@echo "  CMAKE_FLAGS=$(CMAKE_FLAGS)"',
                "",
            ]
        )

        with Path(output_path).open("w", encoding="utf-8") as f:
            f.write("\n".join(lines))


# Example schema for documentation
EXAMPLE_PROJECT_JSON = """{
    "name": "myproject",
    "version": "1.0.0",
    "description": "My awesome project",
    "languages": ["CXX"],
    "cxx_standard": 17,
    "cxx": "g++",
    "include_dirs": ["include", "src"],
    "compile_options": ["-Wall", "-Wextra"],
    "dependencies": [
        "Threads",
        {"name": "OpenSSL", "required": true},
        {
            "name": "fmt",
            "git_repository": "https://github.com/fmtlib/fmt.git",
            "git_tag": "10.1.1"
        }
    ],
    "targets": [
        {
            "name": "mylib",
            "type": "static",
            "sources": ["src/lib.cpp"],
            "include_dirs": ["include"],
            "install": true
        },
        {
            "name": "myapp",
            "type": "executable",
            "sources": ["src/main.cpp"],
            "link_libraries": ["mylib", "Threads::Threads", "OpenSSL::SSL"],
            "install": true
        }
    ],
    "variables": {
        "PROJECT_ROOT": "${CMAKE_CURRENT_SOURCE_DIR}"
    }
}"""

EXAMPLE_PROJECT_YAML = """name: myproject
version: 1.0.0
description: My awesome project
languages:
  - CXX
cxx_standard: 17
cxx: g++
include_dirs:
  - include
  - src
compile_options:
  - -Wall
  - -Wextra
dependencies:
  - Threads
  - name: OpenSSL
    required: true
  - name: fmt
    git_repository: https://github.com/fmtlib/fmt.git
    git_tag: "10.1.1"
targets:
  - name: mylib
    type: static
    sources:
      - src/lib.cpp
    include_dirs:
      - include
    install: true
  - name: myapp
    type: executable
    sources:
      - src/main.cpp
    link_libraries:
      - mylib
      - Threads::Threads
      - OpenSSL::SSL
    install: true
variables:
  PROJECT_ROOT: ${CMAKE_CURRENT_SOURCE_DIR}
"""
