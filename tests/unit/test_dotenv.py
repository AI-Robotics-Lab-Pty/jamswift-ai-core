import os
from pathlib import Path

import pytest

from jamswift_ai_core.common import (
    EnvFileError,
    ErrorCode,
    JamSwiftError,
    load_required_env,
    missing_variables,
    parse_dotenv,
    read_dotenv,
)


def write_env(tmp_path: Path, content: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(content, encoding="utf-8")
    return path


def test_parses_plain_assignments_and_skips_blank_lines_and_comments() -> None:
    text = "\n# comment\nA=1\n\n  B = two  \n   # indented comment\n"
    assert parse_dotenv(text) == {"A": "1", "B": "two"}


def test_supports_export_prefix() -> None:
    assert parse_dotenv("export A=1\nexport   B=2") == {"A": "1", "B": "2"}


def test_variable_named_export_is_not_treated_as_prefix() -> None:
    assert parse_dotenv("export=1") == {"export": "1"}


def test_empty_value() -> None:
    assert parse_dotenv("A=\nB=''\nC=\"\"") == {"A": "", "B": "", "C": ""}


def test_value_keeps_equals_signs() -> None:
    assert parse_dotenv("A=x=y=z") == {"A": "x=y=z"}


def test_unquoted_inline_comment_needs_preceding_whitespace() -> None:
    values = parse_dotenv("A=value # comment\nB=http://host/v1#frag\nC=a\t# tab comment")
    assert values == {"A": "value", "B": "http://host/v1#frag", "C": "a"}


def test_single_quotes_are_literal() -> None:
    assert parse_dotenv(r"A='a # b \n c'") == {"A": r"a # b \n c"}


def test_double_quotes_support_escapes() -> None:
    values = parse_dotenv(r'A="line1\nline2\t\"q\" \\ \x"')
    assert values == {"A": 'line1\nline2\t"q" \\ \\x'}


def test_quoted_value_allows_trailing_comment() -> None:
    assert parse_dotenv('A="v # kept"  # comment') == {"A": "v # kept"}


def test_last_assignment_wins() -> None:
    assert parse_dotenv("A=1\nA=2") == {"A": "2"}


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("A=1\nNOT_AN_ASSIGNMENT", 2),
        ("1A=1", 1),
        ("MY-VAR=1", 1),
        ("=1", 1),
        ('A="unterminated', 1),
        ("A='unterminated", 1),
        ('A="v" trailing', 1),
    ],
)
def test_invalid_lines_raise_typed_error_with_line_number(text: str, line: int) -> None:
    with pytest.raises(EnvFileError) as info:
        parse_dotenv(text, source="test.env")
    assert isinstance(info.value, JamSwiftError)
    assert info.value.code is ErrorCode.INVALID_CONFIG
    assert info.value.details == {"source": "test.env", "line": line}


def test_errors_never_expose_values() -> None:
    with pytest.raises(EnvFileError) as info:
        parse_dotenv('SECRET="super-secret-value')
    rendered = f"{info.value} {info.value.to_dict()}"
    assert "super-secret-value" not in rendered


def test_read_dotenv_missing_file_returns_empty(tmp_path: Path) -> None:
    assert read_dotenv(tmp_path / "missing.env") == {}


def test_read_dotenv_missing_required_file_raises(tmp_path: Path) -> None:
    with pytest.raises(EnvFileError) as info:
        read_dotenv(tmp_path / "missing.env", required=True)
    assert info.value.details["path"].endswith("missing.env")


def test_read_dotenv_handles_utf8_bom_and_crlf(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_bytes("﻿A=1\r\nB=ñ\r\n".encode())
    assert read_dotenv(path) == {"A": "1", "B": "ñ"}


def test_read_dotenv_rejects_undecodable_file(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_bytes(b"A=\xff\xfe")
    with pytest.raises(EnvFileError) as info:
        read_dotenv(path)
    assert info.value.details["reason"] == "UnicodeDecodeError"


def test_read_dotenv_reports_path_and_line_on_parse_error(tmp_path: Path) -> None:
    path = write_env(tmp_path, "A=1\nbroken")
    with pytest.raises(EnvFileError) as info:
        read_dotenv(path)
    assert info.value.details == {"source": str(path), "line": 2}


def test_reading_never_touches_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = "JAMSWIFT_TEST_DOTENV_VALUE"
    monkeypatch.setenv(name, "from-process")
    path = write_env(tmp_path, f"{name}=from-file")
    assert read_dotenv(path) == {name: "from-file"}
    assert os.environ[name] == "from-process"


def test_missing_variables_reports_absent_and_blank_in_order() -> None:
    values = {"A": "1", "B": "  ", "D": ""}
    assert missing_variables(values, ["A", "B", "C", "D"], allow_empty={"D"}) == ["B", "C"]


def test_missing_variables_allow_empty_still_requires_presence() -> None:
    assert missing_variables({}, ["A"], allow_empty={"A"}) == ["A"]


def test_load_required_env_returns_all_values(tmp_path: Path) -> None:
    path = write_env(tmp_path, "A=1\nB=\nEXTRA=x")
    assert load_required_env(path, ["A", "B"], allow_empty={"B"}) == {
        "A": "1",
        "B": "",
        "EXTRA": "x",
    }


def test_load_required_env_missing_file_lists_every_name(tmp_path: Path) -> None:
    with pytest.raises(EnvFileError) as info:
        load_required_env(tmp_path / "missing.env", ["A", "B"])
    assert info.value.code is ErrorCode.INVALID_CONFIG
    assert info.value.details["missing"] == ["A", "B"]
    assert "A, B" in info.value.message


def test_load_required_env_lists_missing_and_blank_names(tmp_path: Path) -> None:
    path = write_env(tmp_path, "A=1\nB=  \nD=")
    with pytest.raises(EnvFileError) as info:
        load_required_env(path, ["A", "B", "C", "D"], allow_empty={"D"})
    assert info.value.details["missing"] == ["B", "C"]


def test_load_required_env_errors_never_expose_values(tmp_path: Path) -> None:
    path = write_env(tmp_path, "PRESENT=super-secret-value")
    with pytest.raises(EnvFileError) as info:
        load_required_env(path, ["PRESENT", "ABSENT"])
    assert "super-secret-value" not in f"{info.value} {info.value.to_dict()}"
