"""Read Cookie headers from copied cURL text without running the command."""

import re
import shlex
from urllib.parse import urlsplit


class CookieInputError(ValueError):
    """A copied session value cannot be used as a Cookie header."""


def _cmd_tokens(command):
    # Chrome's CMD format escapes shell characters with carets before Windows
    # passes the command through its normal quoted-argument decoding.
    command = re.sub(r"\^\r?\n", "", command)
    command = re.sub(r"\^(.)", r"\1", command)
    tokens, value = [], []
    quoted = False
    index = 0
    while index < len(command):
        char = command[index]
        if char.isspace() and not quoted:
            if value:
                tokens.append("".join(value))
                value = []
            index += 1
            continue
        if char == "\\":
            start = index
            while index < len(command) and command[index] == "\\":
                index += 1
            count = index - start
            if index < len(command) and command[index] == '"':
                value.append("\\" * (count // 2))
                if count % 2:
                    value.append('"')
                    index += 1
                    continue
                char = '"'
            else:
                value.append("\\" * count)
                continue
        if char == '"':
            if quoted and index + 1 < len(command) and command[index + 1] == '"':
                value.append('"')
                index += 2
                continue
            quoted = not quoted
        else:
            value.append(char)
        index += 1
    if quoted:
        raise CookieInputError("The copied cURL command has incomplete quotes")
    if value:
        tokens.append("".join(value))
    return tokens


def _powershell_tokens(command):
    command = re.sub(r"`\r?\n", "", command)
    tokens, value = [], []
    quote = None
    index = 0
    while index < len(command):
        char = command[index]
        if char == "`" and quote != "'":
            index += 1
            if index >= len(command):
                raise CookieInputError("The copied cURL command has an incomplete escape")
            escaped = command[index]
            value.append({"n": "\n", "r": "\r", "t": "\t"}.get(escaped, escaped))
        elif quote:
            if char == quote:
                if quote == "'" and index + 1 < len(command) and command[index + 1] == "'":
                    value.append("'")
                    index += 1
                else:
                    quote = None
            else:
                value.append(char)
        elif char in ("'", '"'):
            quote = char
        elif char.isspace():
            if value:
                tokens.append("".join(value))
                value = []
        else:
            value.append(char)
        index += 1
    if quote:
        raise CookieInputError("The copied cURL command has incomplete quotes")
    if value:
        tokens.append("".join(value))
    return tokens


def _tokens(command):
    try:
        if re.search(r"\^(?:[\r\n\"&|<>^])", command):
            return _cmd_tokens(command)
        if re.search(r"`(?:\r?\n|[\"`])", command):
            return _powershell_tokens(command)
        return shlex.split(re.sub(r"\\\r?\n", "", command), posix=True)
    except ValueError:
        raise CookieInputError("The copied cURL command has incomplete quotes") from None


def _header(value):
    if not isinstance(value, str):
        raise CookieInputError("Enter a Cookie header or a Flipkart cURL command")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise CookieInputError("Cookies must be a nonempty header on a single line")
    value = value.strip()
    if value.lower().startswith("cookie:"):
        value = value.partition(":")[2].strip()
    if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise CookieInputError("Cookies must be a nonempty header on a single line")
    if not re.match(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+=", value):
        raise CookieInputError("Cookie text must contain a cookie name and value")
    return value


def _target(value):
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower()
        if (url.scheme == "https" and (host == "flipkart.com" or host.endswith(".flipkart.com"))
                and url.username is None and url.password is None):
            return
    except ValueError:
        pass
    raise CookieInputError("Copy the request from an HTTPS Flipkart page")


def cookie_from_input(value):
    """Accept a raw header or the Bash/CMD/PowerShell native-cURL copy formats."""
    if not isinstance(value, str) or not value.strip():
        raise CookieInputError("Enter a Cookie header or a Flipkart cURL command")
    if not re.match(r"curl(?:\.exe)?(?:\s|$)", value.strip(), re.I):
        return _header(value)
    value = value.strip()
    tokens = _tokens(value)
    cookies, targets = [], []
    takes_value = {
        "-X", "--request", "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode",
        "-F", "--form", "--form-string", "-A", "--user-agent", "-e", "--referer",
        "-x", "--proxy", "-o", "--output", "--connect-timeout", "--max-time",
    }
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in ("-b", "--cookie", "-H", "--header", "--url"):
            index += 1
            if index >= len(tokens):
                raise CookieInputError("The copied cURL command is incomplete")
            argument = tokens[index]
        elif token.startswith(("--cookie=", "--header=", "--url=")):
            token, argument = token.split("=", 1)
        elif token.startswith(("-b", "-H")) and len(token) > 2:
            token, argument = token[:2], token[2:]
        elif token in takes_value:
            index += 2
            continue
        elif token.startswith("-"):
            index += 1
            continue
        else:
            targets.append(token)
            index += 1
            continue
        if token in ("-b", "--cookie"):
            cookies.append(_header(argument))
        elif token in ("-H", "--header") and argument.lower().startswith("cookie:"):
            cookies.append(_header(argument))
        elif token == "--url":
            targets.append(argument)
        index += 1
    if not targets:
        raise CookieInputError("The copied cURL command needs its Flipkart destination")
    for target in targets:
        _target(target)
    if not cookies:
        raise CookieInputError("The copied cURL command does not contain a Cookie header")
    if len(set(cookies)) > 1:
        raise CookieInputError("Copy one request with a single account Cookie header")
    return cookies[0]
