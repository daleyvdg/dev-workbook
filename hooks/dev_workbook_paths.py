"""Shared path resolution for dev-workbook's Python tools — the twin of hooks/lib.sh.

Each path resolves in the same order as the hooks:

  1. an explicit argument, then an environment variable  (DEVWB_VAULT, then the pre-3.0
     OBSIDIAN_VAULT / CODE_ROOT)
  2. ${XDG_CONFIG_HOME:-~/.config}/dev-workbook/<name>, then the pre-3.0 .../claudesidion/<name>
  3. the legacy ~/.claude/<name> file                     (obsidian-vault / code-root)
  4. a default                                            (~/ObsidianVault / ~/code)

A config file is one line; surrounding whitespace is trimmed and a leading `~` or `$HOME` is
expanded, as it is in an environment value. On Windows, Git Bash's spelling of a drive path
(`/c/Users/me/Vault`, what `$HOME/Vault` expands to there) reads as `C:/Users/me/Vault`. A
configured path that is still relative is refused: it would resolve against the working
directory — the repo the user opened — so the vault resolves to REFUSED, a path that can never
exist. Keep this and lib.sh in step: the tests check they agree.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path


REFUSED = Path("/dev/null/dev-workbook-vault-path-must-be-absolute")

MSYS_DRIVE = re.compile(r"/([A-Za-z])(?=/|\Z)")


def native(raw: str) -> str:
    """On Windows, a Git Bash drive path (`/c/Users/me`) as Windows spells it (`C:/Users/me`).
    Git Bash converts such paths in the arguments and environment of a program it starts, but not
    in a file, so a config line written from Git Bash (`echo "$HOME/Vault" > ...`) would otherwise
    read as a folder on the current drive. Elsewhere, and for any other path, `raw` unchanged."""
    m = MSYS_DRIVE.match(raw) if os.name == "nt" else None
    return f"{m.group(1).upper()}:/{raw[3:]}" if m else raw


def home() -> Path:
    """The home folder the hooks use: $HOME. Python on Windows reads USERPROFILE and ignores HOME,
    which Git Bash sets, usually to the same folder; where a user points HOME elsewhere, the
    hooks' ~/.config must still be the tools' ~/.config. Elsewhere `Path.home()`, which reads HOME."""
    if os.name == "nt":
        raw = os.environ.get("HOME", "")
        if raw and Path(native(raw)).is_absolute():
            return Path(native(raw))
    return Path.home()


def expand(raw: str) -> Path:
    """A leading `~` or `$HOME` expanded, as lib.sh's absolute_path does."""
    home_dir = str(home())
    if raw == "~" or raw == "$HOME":
        return Path(home_dir)
    if raw.startswith("~/"):
        return Path(home_dir) / raw[2:]
    if raw.startswith("$HOME/"):
        return Path(home_dir) / raw[6:]
    return Path(native(raw))


def lf_stdio() -> None:
    """End printed lines with \n on Windows too, where Python's text streams write \r\n: the hooks
    read these lines in bash, where the \r would stay part of the value (a folder name, a count).
    A no-op elsewhere. Entry points call it first."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(newline="\n")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def bash_exe() -> str:
    """The bash to run the hooks with. On Windows a bare "bash" is looked up System32 first, where
    WSL's bash.exe would run them in Linux against Windows paths; so take Git Bash from PATH, or
    from beside git.exe (Git/cmd/git.exe -> Git/bin/bash.exe). Elsewhere "bash"."""
    if os.name != "nt":
        return "bash"
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        return found
    git = shutil.which("git")
    if git:
        candidate = Path(git).resolve().parent.parent / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return found or "bash"


def config_dir(name: str = "dev-workbook") -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return (Path(base) if base else home() / ".config") / name


def read_path_file(path: Path) -> Path | None:
    """The path a one-line config file names, or None when it is missing or blank."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[:1]
    except (OSError, UnicodeDecodeError):
        return None
    raw = lines[0].strip() if lines else ""
    if not raw:
        return None
    return expand(raw)


def _resolve(explicit: str | None, envs: tuple[str, ...], name: str, legacy: str,
             default: str, refused: Path) -> Path:
    if explicit:
        return expand(explicit) if os.name == "nt" else Path(explicit).expanduser()
    found = next((expand(os.environ[env]) for env in envs if os.environ.get(env, "")), None)
    found = (found
             or read_path_file(config_dir() / name)
             or read_path_file(config_dir("claudesidion") / name)
             or read_path_file(home() / ".claude" / legacy)
             or home() / default)
    return found if found.is_absolute() else refused


def resolve_vault(explicit: str | None = None) -> Path:
    return _resolve(explicit, ("DEVWB_VAULT", "OBSIDIAN_VAULT"), "vault", "obsidian-vault",
                    "ObsidianVault", REFUSED)


def resolve_code_root(explicit: str | None = None) -> Path:
    return _resolve(explicit, ("CODE_ROOT",), "code-root", "code-root", "code", home() / "code")


def _source(envs: tuple[str, ...], name: str, legacy: str) -> str:
    if any(os.environ.get(env, "") for env in envs):
        return "env"
    if read_path_file(config_dir() / name):
        return "config"
    if read_path_file(config_dir("claudesidion") / name):
        return "legacy-config"
    if read_path_file(home() / ".claude" / legacy):
        return "legacy"
    return "default"


def vault_source() -> str:
    """Which tier of `resolve_vault` (no explicit argument) supplied the vault — see `code_root_source`."""
    return _source(("DEVWB_VAULT", "OBSIDIAN_VAULT"), "vault", "obsidian-vault")


def code_root_source() -> str:
    """Which tier of `resolve_code_root` supplied the code root, in the same order as `_resolve`:
    `env`, `config`, `legacy-config` (the pre-3.0 claudesidion dir), `legacy` (~/.claude/code-root)
    or `default`."""
    return _source(("CODE_ROOT",), "code-root", "code-root")


# --- workspace names ---------------------------------------------------------------------------
#
# A workspace is a folder under Projects/ holding a .vault-config.json: `Projects/<Name>/`, or one
# group folder deeper, `Projects/<Group>/<Name>/` (say `Work/` and `Personal/`). A group folder is
# never a workspace itself. Its name, relative to Projects/, is `<Name>` or `<Group>/<Name>`.

# Skills splice a workspace name into shell commands and paths, so each segment is word
# characters, dots, dashes and spaces, and never `..`.
WORKSPACE_SEGMENT = re.compile(r"\w[\w. -]*\Z")
MAX_WORKSPACE_SEGMENTS = 2


def safe_workspace_name(name: str) -> bool:
    """Whether `name` (relative to Projects/) is `<Name>` or `<Group>/<Name>` of safe segments."""
    parts = name.split("/")
    return (1 <= len(parts) <= MAX_WORKSPACE_SEGMENTS and ".." not in name
            and all(WORKSPACE_SEGMENT.fullmatch(p) for p in parts))


def workspace_dirs(vault: Path) -> list[Path]:
    """Every workspace folder under Projects/: its direct children holding a .vault-config.json,
    and the children of the other folders (the groups) that hold one. Symlinks and dot-folders are
    skipped, as they are everywhere else."""
    out: list[Path] = []

    def children(d: Path) -> list[Path]:
        try:
            return sorted(c for c in d.iterdir()
                          if not c.name.startswith(".") and not c.is_symlink() and c.is_dir())
        except OSError:
            return []

    for child in children(vault / "Projects"):
        if (child / ".vault-config.json").is_file():
            out.append(child)
        else:
            out += [g for g in children(child) if (g / ".vault-config.json").is_file()]
    return out
