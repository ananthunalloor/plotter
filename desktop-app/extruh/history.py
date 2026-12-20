"""Undo and redo for the page and the position of the drawing. No GUI code.

The history looks at the settings once for each frame. A change is saved as one step
when the edit is finished (the mouse button is up and no field is active). Thus a
drag with the mouse is one step, and typing a number is one step.
"""

from dataclasses import dataclass, field

MAX_STEPS = 100

# The settings that Undo and Redo restore
FIELDS = (
    "page_name",
    "page_landscape",
    "page_w",
    "page_h",
    "page_x",
    "page_y",
    "margin_left",
    "margin_top",
    "margin_right",
    "margin_bottom",
    "auto_fit",
    "art_scale",
    "art_angle",
    "art_dx",
    "art_dy",
)


def take(cfg) -> dict:
    return {name: getattr(cfg, name) for name in FIELDS}


def same(a: dict, b: dict) -> bool:
    """True if two snapshots are the same layout."""
    for name in FIELDS:
        if name == "art_scale" and a["auto_fit"] and b["auto_fit"]:
            continue  # "Fit" calculates the scale, so it is not an edit
        x, y = a[name], b[name]
        if isinstance(x, float) or isinstance(y, float):
            if abs(x - y) > 0.0005:
                return False
        elif x != y:
            return False
    return True


@dataclass
class LayoutHistory:
    undo_stack: list[dict] = field(default_factory=list)
    redo_stack: list[dict] = field(default_factory=list)
    stable: dict | None = None  # The last settings that no edit was in progress for

    @property
    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def reset(self, cfg):
        """Start again. Use it when a new file is loaded."""
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.stable = take(cfg)

    def update(self, cfg, busy: bool):
        """Call it once for each frame. busy = the user is in the middle of an edit."""
        now = take(cfg)
        if self.stable is None:
            self.stable = now
        elif not same(now, self.stable):
            if busy:
                return  # Wait until the edit is finished
            self.undo_stack.append(self.stable)
            del self.undo_stack[:-MAX_STEPS]
            self.redo_stack.clear()
            self.stable = now
        elif not busy:
            self.stable = now  # Keep the calculated scale of "Fit" up to date

    def _restore(self, cfg, snap: dict):
        for name, value in snap.items():
            setattr(cfg, name, value)
        self.stable = take(cfg)

    def undo(self, cfg) -> bool:
        self.update(cfg, busy=False)  # Save an edit that is not saved yet
        if not self.undo_stack:
            return False
        self.redo_stack.append(take(cfg))
        self._restore(cfg, self.undo_stack.pop())
        return True

    def redo(self, cfg) -> bool:
        self.update(cfg, busy=False)  # An edit that is not saved yet ends the redo list
        if not self.redo_stack:
            return False
        self.undo_stack.append(take(cfg))
        self._restore(cfg, self.redo_stack.pop())
        return True
