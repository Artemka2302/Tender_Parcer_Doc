import pytest

from tender_parser.archive import ArchiveSecurityError, _validate_member_path


@pytest.mark.parametrize(
    "value",
    ["../escape.txt", "/etc/passwd", "C:/Windows/system.ini", "folder/../../escape"],
)
def test_rejects_unsafe_archive_paths(value: str) -> None:
    with pytest.raises(ArchiveSecurityError):
        _validate_member_path(value)


@pytest.mark.parametrize("value", ["document.docx", "folder/table.xlsx", "папка/файл.pdf"])
def test_accepts_safe_archive_paths(value: str) -> None:
    _validate_member_path(value)
