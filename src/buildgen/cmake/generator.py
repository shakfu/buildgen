"""CMakeLists.txt generator class."""

from pathlib import Path

from buildgen.cmake.functions import Cm
from buildgen.cmake.variables import CMakeCacheVar, CMakeOption, CMakeVar
from buildgen.common.base import BaseGenerator
from buildgen.common.utils import PathLike, UniqueList

_NEEDS_QUOTES = set(' \t()#"')


def _cmake_path(path: str) -> str:
    """Return *path* as one CMake argument: forward slashes, quoted if needed.

    CMake reads ``\\`` as an escape, and splits unquoted arguments on
    whitespace and parentheses. An already-quoted path is left alone.

    Raises ValueError for a ``;``: CMake splits lists on it, and neither
    ``\\;`` nor ``$<SEMICOLON>`` survives every command that takes a path.
    """
    if ";" in path:
        raise ValueError(f"CMake cannot express a path containing ';': {path!r}")
    if len(path) > 1 and path[0] == path[-1] == '"':
        return path
    path = path.replace("\\", "/")
    if _NEEDS_QUOTES.intersection(path):
        return '"' + path.replace('"', '\\"') + '"'
    return path


def _cmake_paths(paths: list[str] | None) -> list[str]:
    """Apply `_cmake_path` to each of *paths*."""
    return [_cmake_path(p) for p in paths or []]


class CMakeWriter:
    """Handles writing CMakeLists.txt contents."""

    def __init__(self, path: PathLike):
        self.path = path
        self.lines: list[str] = []

    def write(self, line: str = "") -> None:
        """Add a line to the buffer."""
        self.lines.append(line)

    def close(self) -> None:
        """Write buffer to file."""
        with Path(self.path).open("w", encoding="utf8") as f:
            f.write("\n".join(self.lines))
            f.write("\n")


class CMakeListsGenerator(BaseGenerator):
    """Generates CMakeLists.txt for C/C++ projects."""

    def __init__(self, path: PathLike = "CMakeLists.txt", strict: bool = False):
        super().__init__(path, strict)
        self.cmake_version = "3.16"
        self.project_name: str | None = None
        self.project_version: str | None = None
        self.project_description: str | None = None
        self.project_languages: list[str] = ["CXX"]

        # Target tracking
        self.executables: dict[str, dict] = {}
        self.libraries: dict[str, dict] = {}

        # Dependencies
        self.find_packages: UniqueList = UniqueList()
        self.fetchcontent_deps: UniqueList = UniqueList()

        # Global settings
        self.cxx_standard: int | None = None
        self.cxx_standard_required: bool = True
        self.cxx_extensions: bool = False
        self.c_standard: int | None = None
        self.c_standard_required: bool = True
        self.c_extensions: bool = False

        # Custom commands/content
        self.custom_sections: list[str] = []
        self.install_targets: UniqueList = UniqueList()

        # Cache variables written above project(); see add_cache_variable.
        self.pre_project_vars: list[str] = []

        # Writer
        self.writer = CMakeWriter(path)

    def write(self, text: str = "") -> None:
        """Write a line to the CMakeLists.txt."""
        self.writer.write(text)

    def close(self) -> None:
        """Close the CMakeLists.txt."""
        self.writer.close()

    def set_project(
        self,
        name: str,
        version: str | None = None,
        description: str | None = None,
        languages: list[str] | None = None,
    ) -> None:
        """Set project information."""
        self.project_name = name
        self.project_version = version
        self.project_description = description
        if languages:
            self.project_languages = languages

    def set_cmake_version(self, version: str) -> None:
        """Set minimum required CMake version."""
        self.cmake_version = version

    def set_cxx_standard(
        self, standard: int, required: bool = True, extensions: bool = False
    ) -> None:
        """Set C++ standard for all targets."""
        self.cxx_standard = standard
        self.cxx_standard_required = required
        self.cxx_extensions = extensions

    def set_c_standard(
        self, standard: int, required: bool = True, extensions: bool = False
    ) -> None:
        """Set C standard for all targets."""
        self.c_standard = standard
        self.c_standard_required = required
        self.c_extensions = extensions

    def add_variable(self, key: str, value: str, var_type=CMakeVar) -> None:
        """Add a variable to the CMakeLists.txt."""
        self.vars[key] = var_type(key, value)
        self.var_order.append(key)

    def add_cache_variable(
        self,
        key: str,
        value: str,
        var_type: str = "STRING",
        docstring: str = "",
        force: bool = False,
        before_project: bool = False,
    ) -> None:
        """Add a cache variable.

        Args:
            key: Variable name.
            value: Variable value.
            var_type: CMake cache type.
            docstring: Cache entry documentation.
            force: Overwrite an existing cache entry.
            before_project: Emit above ``project()``. Compiler, toolchain, and
                system variables are read while ``project()`` runs; CMake
                ignores them, without error, when they are set after it.
        """
        self.vars[key] = CMakeCacheVar(key, value, var_type, docstring, force)
        if before_project:
            self.pre_project_vars.append(key)
        else:
            self.var_order.append(key)

    def add_option(self, name: str, docstring: str, default: bool = False) -> None:
        """Add an option (boolean cache variable)."""
        self.vars[name] = CMakeOption(name, docstring, default)
        self.var_order.append(name)

    def add_executable(
        self,
        name: str,
        sources: list[str],
        include_dirs: list[str] | None = None,
        link_libraries: list[str] | None = None,
        compile_definitions: list[str] | None = None,
        compile_options: list[str] | None = None,
        link_options: list[str] | None = None,
    ) -> None:
        """Add an executable target."""
        self.executables[name] = {
            "sources": _cmake_paths(sources),
            "include_dirs": _cmake_paths(include_dirs),
            "link_libraries": link_libraries or [],
            "compile_definitions": compile_definitions or [],
            "compile_options": compile_options or [],
            "link_options": link_options or [],
        }

    def add_library(
        self,
        name: str,
        sources: list[str],
        lib_type: str = "STATIC",
        include_dirs: list[str] | None = None,
        link_libraries: list[str] | None = None,
        compile_definitions: list[str] | None = None,
        compile_options: list[str] | None = None,
        link_options: list[str] | None = None,
    ) -> None:
        """Add a library target."""
        self.libraries[name] = {
            "sources": _cmake_paths(sources),
            "lib_type": lib_type,
            "include_dirs": _cmake_paths(include_dirs),
            "link_libraries": link_libraries or [],
            "compile_definitions": compile_definitions or [],
            "compile_options": compile_options or [],
            "link_options": link_options or [],
        }

    def add_target(
        self, name: str, recipe: str | None = None, deps: list[str] | None = None
    ) -> None:
        """Add a target (BaseGenerator interface).

        For CMake, this adds an executable with sources from deps.
        """
        sources = deps or []
        self.add_executable(name, sources)

    def add_find_package(
        self,
        package: str,
        version: str | None = None,
        required: bool = True,
        components: list[str] | None = None,
    ) -> None:
        """Add a find_package dependency."""
        self.find_packages.add(
            {
                "package": package,
                "version": version,
                "required": required,
                "components": components,
            }
        )

    def add_fetchcontent(
        self,
        name: str,
        git_repository: str | None = None,
        git_tag: str | None = None,
        url: str | None = None,
    ) -> None:
        """Add a FetchContent dependency."""
        self.fetchcontent_deps.add(
            {
                "name": name,
                "git_repository": git_repository,
                "git_tag": git_tag,
                "url": url,
            }
        )

    def add_install_target(self, *targets: str) -> None:
        """Add targets to install."""
        for target in targets:
            self.install_targets.add(target)

    def add_custom(self, content: str) -> None:
        """Add custom CMake content."""
        self.custom_sections.append(content)

    def add_include_dirs(self, *entries, **kwargs) -> None:
        """Add global include directories."""
        for entry in _cmake_paths(list(entries)):
            self.include_dirs.add(entry)

    def add_cflags(self, *entries, **kwargs) -> None:
        """Add global C compiler flags."""
        self.cflags.extend(entries)

    def add_cxxflags(self, *entries, **kwargs) -> None:
        """Add global C++ compiler flags."""
        self.cxxflags.extend(entries)

    def add_link_dirs(self, *entries, **kwargs) -> None:
        """Add global link directories."""
        for entry in _cmake_paths(list(entries)):
            self.link_dirs.add(entry)

    def add_ldlibs(self, *entries, **kwargs) -> None:
        """Add global link libraries."""
        self.ldlibs.extend(entries)

    def add_ldflags(self, *entries, **kwargs) -> None:
        """Add global linker flags."""
        self.ldflags.extend(entries)

    def _write_header(self) -> None:
        """Write CMake header (minimum version, project)."""
        self.write(Cm.minimum_required(self.cmake_version))
        self.write()

        if self.pre_project_vars:
            self.write("# Toolchain")
            for key in self.pre_project_vars:
                self.write(str(self.vars[key]))
            self.write()

        if self.project_name:
            self.write(
                Cm.project(
                    self.project_name,
                    version=self.project_version,
                    description=self.project_description,
                    languages=self.project_languages,
                )
            )
            self.write()

    def _write_standards(self) -> None:
        """Write C and C++ standard settings."""
        if self.c_standard:
            self.write("# C Standard")
            self.write(f"set(CMAKE_C_STANDARD {self.c_standard})")
            self.write(
                f"set(CMAKE_C_STANDARD_REQUIRED {'ON' if self.c_standard_required else 'OFF'})"
            )
            self.write(
                f"set(CMAKE_C_EXTENSIONS {'ON' if self.c_extensions else 'OFF'})"
            )
            self.write()
        if self.cxx_standard:
            self.write("# C++ Standard")
            self.write(f"set(CMAKE_CXX_STANDARD {self.cxx_standard})")
            self.write(
                f"set(CMAKE_CXX_STANDARD_REQUIRED {'ON' if self.cxx_standard_required else 'OFF'})"
            )
            self.write(
                f"set(CMAKE_CXX_EXTENSIONS {'ON' if self.cxx_extensions else 'OFF'})"
            )
            self.write()

    def _write_variables(self) -> None:
        """Write variables."""
        if self.var_order:
            self.write("# Variables")
            for key in self.var_order:
                var = self.vars[key]
                self.write(str(var))
            self.write()

    def _write_global_settings(self) -> None:
        """Write global compiler/linker settings."""
        if self.include_dirs:
            self.write("# Global include directories")
            dirs = " ".join(self.include_dirs)
            self.write(f"include_directories({dirs})")
            self.write()

        if self.link_dirs:
            self.write("# Global link directories")
            dirs = " ".join(self.link_dirs)
            self.write(f"link_directories({dirs})")
            self.write()

        if self.cxxflags:
            self.write("# Global compile options")
            flags = " ".join(self.cxxflags)
            self.write(f"add_compile_options({flags})")
            self.write()

        if self.ldflags:
            self.write("# Global link options")
            flags = " ".join(self.ldflags)
            self.write(f"add_link_options({flags})")
            self.write()

    def _write_dependencies(self) -> None:
        """Write dependency finding."""
        if self.find_packages:
            self.write("# Dependencies")
            for dep in self.find_packages:
                self.write(
                    Cm.find_package(
                        dep["package"],
                        version=dep["version"],
                        required=dep["required"],
                        components=dep["components"],
                    )
                )
            self.write()

        if self.fetchcontent_deps:
            self.write("# FetchContent dependencies")
            self.write("include(FetchContent)")
            for dep in self.fetchcontent_deps:
                self.write()
                parts = [f"FetchContent_Declare({dep['name']}"]
                if dep["git_repository"]:
                    parts.append(f"    GIT_REPOSITORY {dep['git_repository']}")
                    if dep["git_tag"]:
                        parts.append(f"    GIT_TAG {dep['git_tag']}")
                elif dep["url"]:
                    parts.append(f"    URL {dep['url']}")
                self.write("\n".join(parts) + ")")

            names = " ".join(d["name"] for d in self.fetchcontent_deps)
            self.write()
            self.write(f"FetchContent_MakeAvailable({names})")
            self.write()

    def _write_libraries(self) -> None:
        """Write library targets."""
        if self.libraries:
            self.write("# Libraries")
            for name, config in self.libraries.items():
                # An INTERFACE library accepts only INTERFACE properties.
                interface = config["lib_type"] == "INTERFACE"
                public = "INTERFACE" if interface else "PUBLIC"
                private = "INTERFACE" if interface else "PRIVATE"
                self.write(
                    Cm.add_library(
                        name, *config["sources"], lib_type=config["lib_type"]
                    )
                )

                # MSVC writes no import library for a DLL without exports, so
                # a dependent target cannot link. ELF and Mach-O export all.
                if config["lib_type"] == "SHARED":
                    self.write(
                        Cm.set_target_properties(name, WINDOWS_EXPORT_ALL_SYMBOLS="ON")
                    )

                if config["include_dirs"]:
                    self.write(
                        Cm.target_include_directories(
                            name, *config["include_dirs"], visibility=public
                        )
                    )

                if config["link_libraries"]:
                    self.write(
                        Cm.target_link_libraries(
                            name, *config["link_libraries"], visibility=public
                        )
                    )

                if config["compile_definitions"]:
                    self.write(
                        Cm.target_compile_definitions(
                            name, *config["compile_definitions"], visibility=public
                        )
                    )

                if config["compile_options"]:
                    self.write(
                        Cm.target_compile_options(
                            name, *config["compile_options"], visibility=private
                        )
                    )

                if config["link_options"]:
                    self.write(
                        Cm.target_link_options(
                            name, *config["link_options"], visibility=private
                        )
                    )

                self.write()

    def _write_executables(self) -> None:
        """Write executable targets."""
        if self.executables:
            self.write("# Executables")
            for name, config in self.executables.items():
                self.write(Cm.add_executable(name, *config["sources"]))

                if config["include_dirs"]:
                    self.write(
                        Cm.target_include_directories(
                            name, *config["include_dirs"], visibility="PRIVATE"
                        )
                    )

                if config["link_libraries"]:
                    self.write(
                        Cm.target_link_libraries(
                            name, *config["link_libraries"], visibility="PRIVATE"
                        )
                    )

                if config["compile_definitions"]:
                    self.write(
                        Cm.target_compile_definitions(
                            name, *config["compile_definitions"], visibility="PRIVATE"
                        )
                    )

                if config["compile_options"]:
                    self.write(
                        Cm.target_compile_options(
                            name, *config["compile_options"], visibility="PRIVATE"
                        )
                    )

                if config["link_options"]:
                    self.write(
                        Cm.target_link_options(
                            name, *config["link_options"], visibility="PRIVATE"
                        )
                    )

                self.write()

    def _write_install(self) -> None:
        """Write install rules."""
        if self.install_targets:
            self.write("# Install")
            targets = " ".join(self.install_targets)
            self.write(f"install(TARGETS {targets}")
            self.write("    RUNTIME DESTINATION bin")
            self.write("    LIBRARY DESTINATION lib")
            self.write("    ARCHIVE DESTINATION lib)")
            self.write()

    def _write_custom(self) -> None:
        """Write custom sections."""
        for section in self.custom_sections:
            self.write(section)
            self.write()

    def generate(self) -> None:
        """Generate the CMakeLists.txt file."""
        self._write_header()
        self._write_standards()
        self._write_variables()
        self._write_global_settings()
        self._write_dependencies()
        self._write_libraries()
        self._write_executables()
        self._write_install()
        self._write_custom()
        self.close()
