"""Read addresses, ports and limits from an INI file (nothing is hard-coded)."""
import configparser


def read(path, section):
    cp = configparser.ConfigParser()
    with open(path, encoding="utf-8") as f:
        cp.read_file(f)
    return cp[section]
