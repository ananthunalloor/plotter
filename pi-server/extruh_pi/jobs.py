"""The G-code files on the Pi and the file that is selected."""

from pathlib import Path

from werkzeug.utils import secure_filename

from .config import UPLOAD_DIR, UPLOAD_EXTENSIONS


class UploadError(ValueError):
    """The uploaded file is not accepted. The message says why."""


class UploadStore:
    def __init__(self, directory: Path = UPLOAD_DIR):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.selected: str | None = None

    def path_of(self, name: str) -> Path:
        """The path of a file in the folder. Only the file name is used."""
        return self.directory / Path(name).name

    def list_files(self) -> list[dict]:
        """The G-code files, newest first."""
        paths = sorted(
            self.directory.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True
        )
        return [
            {"name": p.name, "size_kb": round(p.stat().st_size / 1024.0, 1)}
            for p in paths
            if p.is_file() and p.suffix.lower() in UPLOAD_EXTENSIONS
        ]

    def save(self, storage) -> Path:
        """Save an uploaded file and select it. Raise UploadError if it is not G-code."""
        name = secure_filename(storage.filename or "")
        if Path(name).suffix.lower() not in UPLOAD_EXTENSIONS:
            allowed = ", ".join(UPLOAD_EXTENSIONS)
            raise UploadError(f"Only G-code files can be uploaded ({allowed}).")
        dest = self.directory / name
        # Write to a temporary file first. A broken upload then never shows in the list.
        part = dest.with_name(dest.name + ".part")
        try:
            storage.save(part)
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
        self.selected = dest.name
        return dest

    def select(self, name: str) -> bool:
        path = self.path_of(name)
        if not path.is_file():
            return False
        self.selected = path.name
        return True

    def delete(self, name: str) -> str | None:
        """Delete a file. Return its name, or None if it does not exist."""
        path = self.path_of(name)
        if not path.is_file():
            return None
        path.unlink()
        if self.selected == path.name:
            self.selected = None
        return path.name

    def selected_path(self) -> Path | None:
        """The selected file. If none is selected, use the first .gcode file."""
        if self.selected:
            path = self.directory / self.selected
            if path.is_file():
                return path
        files = sorted(self.directory.glob("*.gcode"))
        if files:
            self.selected = files[0].name
            return files[0]
        return None
