"""ProjectConfig output, built for real with make and with CMake.

Substring checks on a generated Makefile passed while it could not compile a
header or link a project library. These tests build and run the output.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import ClassVar

import pytest

from buildgen.common.project import ProjectConfig, TargetConfig

MAKE = shutil.which("make")
CMAKE = shutil.which("cmake")
CC = shutil.which("cc") or shutil.which("gcc")
CXX = shutil.which("c++") or shutil.which("g++")

needs_toolchain = pytest.mark.skipif(
    not (MAKE and CC and CXX), reason="needs make, cc and c++"
)
needs_cmake = pytest.mark.skipif(not CMAKE, reason="needs cmake")


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"{cmd} failed:\n{result.stdout}\n{result.stderr}"
    return result


def _build_with_make(root: Path, config: ProjectConfig, exe: str) -> str:
    """Generate a Makefile in *root*, build it in parallel, run *exe*."""
    config.generate_makefile(root / "Makefile")
    _run([MAKE, "-j4"], root)  # type: ignore[list-item]
    return _run([str(root / exe)], root).stdout.strip()


def _build_with_cmake(root: Path, config: ProjectConfig, exe: str) -> str:
    """Generate CMakeLists.txt in *root*, configure, build, run *exe*."""
    config.generate_cmake(root / "CMakeLists.txt")
    _run([CMAKE, "-S", ".", "-B", "build"], root)  # type: ignore[list-item]
    _run([CMAKE, "--build", "build"], root)  # type: ignore[list-item]
    return _run([str(root / "build" / exe)], root).stdout.strip()


# One header dir, set globally; a static library linked by an executable.
GLOBAL_INCLUDE_TREE = {
    "include/answer.h": "int answer(void);\n",
    "src/lib.cpp": '#include "answer.h"\nint answer(void) { return 42; }\n',
    "src/main.cpp": (
        "#include <cstdio>\n"
        '#include "answer.h"\n'
        'int main() { std::printf("%d\\n", answer()); return 0; }\n'
    ),
}


def _global_include_config(root: Path) -> ProjectConfig:
    return ProjectConfig(
        name="globalinc",
        include_dirs=[str(root / "include")],
        targets=[
            TargetConfig(name="app", sources=["src/main.cpp"], link_libraries=["lib"]),
            TargetConfig(name="lib", target_type="static", sources=["src/lib.cpp"]),
        ],
    )


# Per-target settings only. The library's include dir and definition are
# PUBLIC (CMake semantics), the executable's definition must stay private.
PER_TARGET_TREE = {
    "libinc/value.h": "int value(void);\n",
    "src/value.c": (
        '#include "value.h"\n'
        "#ifdef APP_OFFSET\n"
        '#error "executable definition leaked into the library"\n'
        "#endif\n"
        "int value(void) { return LIB_BASE; }\n"
    ),
    "src/main.c": (
        "#include <stdio.h>\n"
        '#include "value.h"\n'
        'int main(void) { printf("%d\\n", value() + APP_OFFSET + LIB_BASE - 40); '
        "return 0; }\n"
    ),
}


def _per_target_config() -> ProjectConfig:
    # Executable first: it then builds the library as its prerequisite, which
    # is where target-scoped make variables would leak.
    return ProjectConfig(
        name="pertarget",
        languages=["C"],
        targets=[
            TargetConfig(
                name="app",
                sources=["src/main.c"],
                link_libraries=["value"],
                compile_definitions=["APP_OFFSET=2"],
            ),
            TargetConfig(
                name="value",
                target_type="static",
                sources=["src/value.c"],
                include_dirs=["libinc"],
                compile_definitions=["LIB_BASE=40"],
            ),
        ],
    )


# C executable -> shared C++ library -> static C++ library.
TRANSITIVE_TREE = {
    "src/base.cpp": "int base() { return 40; }\n",
    "src/mid.cpp": (
        "#include <string>\n"
        "int base();\n"
        'extern "C" int mid(void) { return base() + (int)std::string("ab").size(); }\n'
    ),
    "src/main.c": (
        '#include <stdio.h>\nint mid(void);\nint main(void) { printf("%d\\n", mid()); '
        "return 0; }\n"
    ),
}


def _transitive_config() -> ProjectConfig:
    return ProjectConfig(
        name="transitive",
        languages=["C", "CXX"],
        targets=[
            TargetConfig(name="app", sources=["src/main.c"], link_libraries=["mid"]),
            TargetConfig(
                name="mid",
                target_type="shared",
                sources=["src/mid.cpp"],
                link_libraries=["base"],
            ),
            TargetConfig(name="base", target_type="static", sources=["src/base.cpp"]),
        ],
    )


@needs_toolchain
class TestMakefileBuilds:
    def test_global_include_dirs_and_project_library(self, tmp_path):
        _write_tree(tmp_path, GLOBAL_INCLUDE_TREE)
        config = _global_include_config(tmp_path)
        assert _build_with_make(tmp_path, config, "app") == "42"

    def test_per_target_settings(self, tmp_path):
        _write_tree(tmp_path, PER_TARGET_TREE)
        assert _build_with_make(tmp_path, _per_target_config(), "app") == "42"

    def test_transitive_shared_and_static_libraries(self, tmp_path):
        _write_tree(tmp_path, TRANSITIVE_TREE)
        assert _build_with_make(tmp_path, _transitive_config(), "app") == "42"


@needs_toolchain
@needs_cmake
class TestCMakeBuilds:
    """The same configs through CMake, so the two backends stay in step."""

    def test_global_include_dirs_and_project_library(self, tmp_path):
        _write_tree(tmp_path, GLOBAL_INCLUDE_TREE)
        config = _global_include_config(tmp_path)
        assert _build_with_cmake(tmp_path, config, "app") == "42"

    def test_per_target_settings(self, tmp_path):
        _write_tree(tmp_path, PER_TARGET_TREE)
        assert _build_with_cmake(tmp_path, _per_target_config(), "app") == "42"

    def test_transitive_shared_and_static_libraries(self, tmp_path):
        _write_tree(tmp_path, TRANSITIVE_TREE)
        assert _build_with_cmake(tmp_path, _transitive_config(), "app") == "42"


class TestRepeatedFlags:
    """Flag lists keep repeats: the repeated token is often an argument."""

    FLAGS: ClassVar[list[str]] = ["-framework", "Cocoa", "-framework", "Metal"]

    def _config(self) -> ProjectConfig:
        return ProjectConfig(
            name="flags",
            compile_options=["-include", "a.h", "-include", "b.h"],
            link_options=self.FLAGS,
            targets=[
                TargetConfig(name="app", sources=["main.cpp"], link_options=self.FLAGS)
            ],
        )

    def test_makefile(self, tmp_path):
        self._config().generate_makefile(tmp_path / "Makefile")
        content = (tmp_path / "Makefile").read_text()
        assert "LDFLAGS += -framework Cocoa -framework Metal" in content
        assert "-include a.h -include b.h" in content
        assert "$(LDFLAGS) -framework Cocoa -framework Metal $(LDLIBS)" in content

    def test_cmake(self, tmp_path):
        self._config().generate_cmake(tmp_path / "CMakeLists.txt")
        content = (tmp_path / "CMakeLists.txt").read_text()
        assert "add_link_options(-framework Cocoa -framework Metal)" in content
        assert "add_compile_options(-include a.h -include b.h)" in content
        assert (
            "target_link_options(app PRIVATE -framework Cocoa -framework Metal)"
            in content
        )


class TestTargetTypeCase:
    """`type` is case-insensitive in validation and in both generators."""

    DATA: ClassVar[dict] = {
        "name": "cased",
        "targets": [
            {"name": "app", "type": "Executable", "sources": ["main.cpp"]},
            {"name": "core", "type": "STATIC", "sources": ["core.cpp"]},
        ],
    }

    def test_validates(self):
        assert ProjectConfig.from_dict(self.DATA).validate(self.DATA) == []

    def test_makefile_emits_both_rules(self, tmp_path):
        ProjectConfig.from_dict(self.DATA).generate_makefile(tmp_path / "Makefile")
        content = (tmp_path / "Makefile").read_text()
        assert "\napp: main.o\n" in content
        assert "\nlibcore.a: core.o\n" in content

    def test_cmake_keeps_the_executable(self, tmp_path):
        config = ProjectConfig.from_dict(self.DATA)
        config.generate_cmake(tmp_path / "CMakeLists.txt")
        content = (tmp_path / "CMakeLists.txt").read_text()
        assert "add_executable(app main.cpp)" in content
        assert "add_library(core STATIC core.cpp)" in content


def test_link_cycle_is_rejected(tmp_path):
    config = ProjectConfig(
        name="cycle",
        targets=[
            TargetConfig(
                name="a", target_type="static", sources=["a.cpp"], link_libraries=["b"]
            ),
            TargetConfig(
                name="b", target_type="static", sources=["b.cpp"], link_libraries=["a"]
            ),
            TargetConfig(name="app", sources=["main.cpp"], link_libraries=["a"]),
        ],
    )
    with pytest.raises(ValueError, match="link cycle"):
        config.generate_makefile(tmp_path / "Makefile")


# An interface library (header + definition) and an object library, both linked
# by an executable. The interface header is not on any global include path.
OBJECT_INTERFACE_TREE = {
    "hdr/hv.h": "#define HV (HV_BASE + 2)\n",
    "parts/part.c": "int part(void) { return 0; }\n",
    "src/main.c": (
        "#include <stdio.h>\n"
        '#include "hv.h"\n'
        "int part(void);\n"
        'int main(void) { printf("%d\\n", HV + part()); return 0; }\n'
    ),
}


def _object_interface_config() -> ProjectConfig:
    return ProjectConfig(
        name="objiface",
        languages=["C"],
        targets=[
            TargetConfig(
                name="app", sources=["src/main.c"], link_libraries=["hv", "parts"]
            ),
            TargetConfig(
                name="hv",
                target_type="interface",
                include_dirs=["hdr"],
                compile_definitions=["HV_BASE=40"],
            ),
            TargetConfig(name="parts", target_type="object", sources=["parts/part.c"]),
        ],
    )


@needs_toolchain
def test_object_and_interface_libraries_with_make(tmp_path):
    _write_tree(tmp_path, OBJECT_INTERFACE_TREE)
    assert _build_with_make(tmp_path, _object_interface_config(), "app") == "42"


@needs_toolchain
@needs_cmake
def test_object_and_interface_libraries_with_cmake(tmp_path):
    _write_tree(tmp_path, OBJECT_INTERFACE_TREE)
    assert _build_with_cmake(tmp_path, _object_interface_config(), "app") == "42"


@needs_toolchain
def test_interface_only_project_makes_nothing(tmp_path):
    config = ProjectConfig(
        name="hdronly",
        targets=[TargetConfig(name="h", target_type="interface")],
    )
    config.generate_makefile(tmp_path / "Makefile")
    _run([MAKE], tmp_path)  # type: ignore[list-item]


def test_unknown_target_type_is_rejected(tmp_path):
    config = ProjectConfig(
        name="bad", targets=[TargetConfig(name="x", target_type="module")]
    )
    with pytest.raises(ValueError, match="unknown type module"):
        config.generate_makefile(tmp_path / "Makefile")


def test_c_standard_reaches_cmake(tmp_path):
    config = ProjectConfig(
        name="cstd",
        languages=["C"],
        c_standard=11,
        targets=[TargetConfig(name="app", sources=["main.c"])],
    )
    config.generate_cmake(tmp_path / "CMakeLists.txt")
    content = (tmp_path / "CMakeLists.txt").read_text()
    assert "set(CMAKE_C_STANDARD 11)" in content
    assert "set(CMAKE_C_STANDARD_REQUIRED ON)" in content


def test_readme_api_names_import():
    from buildgen import DependencyConfig, ProjectConfig, TargetConfig  # noqa: F401
