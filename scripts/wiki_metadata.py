"""Shared, lossless frontmatter parsing and content fingerprints."""
import datetime
import hashlib

from okf_metadata import FRONTMATTER_RE, UniqueKeyLoader, split_frontmatter


def body_sha256(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def content_sha256(content):
    # Ignore only the final line terminator; indentation and other whitespace matter.
    return body_sha256(content.rstrip("\r\n"))


def raw_content(body):
    return body.removeprefix("\r\n") if body.startswith("\r\n") else body.removeprefix("\n")


def parse_datetime(value):
    if isinstance(value, datetime.datetime):
        result = value
    elif isinstance(value, datetime.date):
        result = datetime.datetime.combine(value, datetime.time.min)
    elif isinstance(value, str):
        try:
            result = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=datetime.timezone.utc)
    return result.astimezone(datetime.timezone.utc)
