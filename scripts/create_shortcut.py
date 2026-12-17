"""Create a machine-local Explorer entry that never launches cmd.exe."""
from pathlib import Path

from win32com.client.dynamic import Dispatch


def create_shortcut(root):
    target = root / ".venv/Scripts/pythonw.exe"
    if not target.is_file():
        raise FileNotFoundError(target)
    link = Dispatch("WScript.Shell").CreateShortcut(str(root / "StudyPage.lnk"))
    link.TargetPath = str(target)
    link.WorkingDirectory = str(root)
    link.Arguments = '"scripts\\launch.py"'
    link.Description = "StudyPage"
    link.Save()


if __name__ == "__main__":
    create_shortcut(Path(__file__).resolve().parents[1])
