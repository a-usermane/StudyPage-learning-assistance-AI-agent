import json
import logging


def placement(path, areas):
    """Use physical WinForms work areas; the primary screen comes first."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        x, y, w, h = (int(saved[k]) for k in ("x", "y", "width", "height"))
        area = next(a for a in areas if a[0] <= x + w // 2 < a[0] + a[2]
                    and a[1] <= y + h // 2 < a[1] + a[3])
        maximized = saved.get("maximized") is True
    except (OSError, ValueError, TypeError, KeyError, StopIteration, OverflowError):
        left, top, width, height = area = areas[0]
        w, h = min(1440, width - 48), min(900, height - 48)
        x, y = left + (width - w) // 2, top + (height - h) // 2
        maximized = False
    left, top, width, height = area
    w, h = min(width, max(560, w)), min(height, max(420, h))
    return max(left, min(x, left + width - w)), max(top, min(y, top + height - h)), w, h, maximized


def save(path, bounds, maximized):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(x=bounds.X, y=bounds.Y, width=bounds.Width,
                                       height=bounds.Height, maximized=maximized)), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logging.exception("Cannot save window position")
