import subprocess

# Pass as creationflags to every program the server starts, so none opens a console window
# when the server itself has no visible console (Windows only; 0 elsewhere).
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
