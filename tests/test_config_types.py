"""Wrong-typed config values are reported by path, not as AttributeErrors."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from buildgen.common.project import ProjectConfig, TargetConfig, config_type_errors


@pytest.mark.parametrize(
    ("data", "error"),
    [
        ([], "configuration must be a mapping"),
        ({}, "name is required"),
        ({"name": 5}, "name must be a string"),
        ({"name": "p", "targets": "abc"}, "targets must be a list"),
        ({"name": "p", "targets": [3]}, "targets[0] must be a mapping"),
        ({"name": "p", "targets": [{}]}, "targets[0].name is required"),
        (
            {"name": "p", "targets": [{"name": "a", "sources": "a.c"}]},
            "targets[0].sources must be a list of strings",
        ),
        (
            {"name": "p", "targets": [{"name": "a", "install": "yes"}]},
            "targets[0].install must be true or false",
        ),
        ({"name": "p", "cxx_standard": True}, "cxx_standard must be an integer"),
        ({"name": "p", "include_dirs": None}, "include_dirs must be a list of strings"),
        (
            {"name": "p", "dependencies": [3]},
            "dependencies[0] must be a string or a mapping",
        ),
        (
            {"name": "p", "dependencies": [{"name": "z", "components": "a"}]},
            "dependencies[0].components must be a list of strings",
        ),
        ({"name": "p", "profiles": []}, "profiles must be a mapping"),
        (
            {"name": "p", "profiles": {"c": {"cmake_variables": {"A": [1]}}}},
            "profiles.c.cmake_variables must be a mapping of names to strings",
        ),
        ({"name": "p", "variables": {"A": True}}, "variables must be a mapping"),
    ],
)
def test_type_error_is_reported_by_path(data, error):
    errors = config_type_errors(data)
    assert any(e.startswith(error) for e in errors), errors
    with pytest.raises(ValueError, match="Invalid project configuration"):
        ProjectConfig.from_dict(data)


def test_all_errors_are_reported_together():
    data = {"name": 5, "targets": [{"name": "a", "sources": "a.c"}], "cc": 1}
    assert len(config_type_errors(data)) == 3


def test_valid_config_has_no_errors():
    data = {
        "name": "p",
        "cxx_standard": 17,
        "c_standard": None,
        "dependencies": ["Threads", {"name": "fmt", "git_tag": "10.1.1"}],
        "targets": [{"name": "app", "sources": ["main.cpp"], "install": True}],
        "profiles": {"clang": {"cxx": "clang++", "cmake_variables": {"X": "1"}}},
    }
    assert config_type_errors(data) == []


def test_target_config_instances_are_accepted():
    data = {"name": "p", "targets": [TargetConfig(name="app")]}
    assert config_type_errors(data) == []
    assert ProjectConfig.from_dict(data).targets[0].name == "app"


def test_yaml_numbers_are_converted():
    """YAML reads `version: 1.0` as a float; it must not become an error."""
    data = {
        "name": "p",
        "version": 1.0,
        "cmake_minimum_version": 3.2,
        "cxx_standard": "17",
        "variables": {"N": 1},
        "dependencies": [{"name": "fmt", "version": 10, "git_tag": 11}],
        "profiles": {"p": {"cmake_variables": {"X": 2}}},
    }
    config = ProjectConfig.from_dict(data)
    assert config.version == "1.0"
    assert config.cmake_minimum_version == "3.2"
    assert config.cxx_standard == 17
    assert config.variables == {"N": "1"}
    assert config.dependencies[0].version == "10"
    assert config.dependencies[0].git_tag == "11"
    assert config.profiles["p"].cmake_variables == {"X": "2"}


def test_validate_cli_prints_each_error(tmp_path):
    path = tmp_path / "project.json"
    path.write_text(json.dumps({"name": 5, "targets": "abc"}))
    result = subprocess.run(
        [sys.executable, "-m", "buildgen", "validate", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    lines = result.stderr.strip().splitlines()
    assert lines == [
        f"{path}: name must be a string",
        f"{path}: targets must be a list",
    ]
