import re


HOME_TYPES = {
    "towel": "BTW",
    "bedsheet": "BDS",
    "curtain": "CRN",
    "sofa cover": "SLI",
    "chair cover": "SLI",
    "blanket": "BLA",
    "dohar": "BLA",
    "comforter": "BLA",
    "mattress protector": "MTP",
}


def valid_catalog_pid(pid, prefix=None):
    prefixes = {prefix} if prefix else {"WAT", *HOME_TYPES.values()}
    return isinstance(pid, str) and bool(re.fullmatch(r"[A-Z0-9]{16}", pid)) and pid[:3] in prefixes
