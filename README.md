# Windows FPS overlay

This small Python overlay displays a game's frame-present rate in the top-right
corner. It uses [PresentMon](https://github.com/GameTechDev/PresentMon) to read
the game's presented frames; it does not inject code into the game.

## Requirements

- Windows 10 or later
- Python 3 with Tkinter (the standard python.org installer includes it)
- `PresentMon.exe` from the official [PresentMon releases](https://github.com/GameTechDev/PresentMon/releases)

Put `PresentMon.exe` beside `fps_overlay.py`, or provide its path with
`--presentmon`. In Command Prompt or PowerShell, run:

```powershell
python .\fps_overlay.py game.exe
```

Replace `game.exe` with the game's executable name (not its full path). The
overlay is click-through and stays topmost. Press **Ctrl+Shift+F12** to close
it. Borderless/windowed games are supported; exclusive-fullscreen games may
cover the overlay. If PresentMon reports access denied, follow its
Performance Log Users permission guidance or run the program with appropriate
permissions.
