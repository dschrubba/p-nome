"""
gnome.config
============
Reads gnome.ini from the directory containing main.py.

gnome.ini format:
    [game]
    data_dir = G:\\path\\to\\G-NOME
"""

import os
try:
    import configparser
except ImportError:
    import ConfigParser as configparser   # Python 2 fallback (shouldn't be needed)


_INI_NAME = "gnome.ini"


def _find_ini():
    # Look next to main.py (two levels up from this file: gnome/config.py -> gnome/ -> project/)
    here = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.join(os.path.dirname(here), _INI_NAME)
    if os.path.isfile(candidate):
        return candidate
    # Also try current working directory
    cwd = os.path.join(os.getcwd(), _INI_NAME)
    if os.path.isfile(cwd):
        return cwd
    return None


def get_game_dir():
    """
    Return the game data directory from gnome.ini.
    Raises FileNotFoundError if the ini is missing or data_dir is not set.
    """
    ini_path = _find_ini()
    if ini_path is None:
        raise FileNotFoundError(
            f"'{_INI_NAME}' not found. "
            "Create it next to main.py with:\n\n"
            "  [game]\n"
            "  data_dir = C:\\path\\to\\G-NOME\n"
        )

    cfg = configparser.ConfigParser()
    cfg.read(ini_path)

    try:
        data_dir = cfg.get("game", "data_dir").strip()
    except (configparser.NoSectionError, configparser.NoOptionError):
        raise FileNotFoundError(
            f"'{_INI_NAME}' is missing the [game] / data_dir key."
        )

    if not os.path.isdir(data_dir):
        raise FileNotFoundError(
            f"data_dir in '{_INI_NAME}' does not exist: {data_dir}"
        )

    return data_dir
