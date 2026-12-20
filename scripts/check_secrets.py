#!/usr/bin/env python3
"""Automated secret, credential, and PII leak scanner for tracked files and git history."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# High-confidence API key / OAuth token / credential regexes
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Google API Key (AIza...)", re.compile(r"AIza[0-9A-Za-z_-]{20,}")),
    ("Google Vertex/AI Token (AQ.Ab...)", re.compile(r"AQ\.Ab[0-9A-Za-z_-]{15,}")),
    ("GitHub OAuth Token (gho_...)", re.compile(r"\bgho_[0-9A-Za-z_]{10,}")),
    ("GitHub PAT (ghp_...)", re.compile(r"\bghp_[0-9A-Za-z_]{10,}")),
    ("Google OAuth Access Token (ya29...)", re.compile(r"\bya29\.[0-9A-Za-z_-]{15,}")),
    ("Google OAuth Refresh Token (1//...)", re.compile(r"1//[0-9A-Za-z_-]{20,}")),
    ("Google OAuth Client ID", re.compile(r"\b\d{10,14}-[A-Za-z0-9_-]{16,}\.apps\.googleusercontent\.com\b")),
    ("Private Key PEM Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("Personal /home/<user> path", re.compile(r"/home/(?!user\b|your[-_]?user\b|<)[a-zA-Z0-9._-]+")),
    ("Personal /Users/<user> path", re.compile(r"/Users/(?!user\b|your[-_]?user\b|<)[a-zA-Z0-9._-]+")),
)

# Forbidden tracked filenames (template *.example files are explicitly allowed)
FORBIDDEN_FILE_PATTERNS: tuple[str, ...] = (
    "lyra_local_secrets.hpp",
    "local.properties",
    "token_*.json",
    "credentials*.json",
    ".env",
    ".env.*",
    "config.json",
)

# SHA-256 (first 24 hex chars) of normalized personal identifiers/bigrams so zero PII appears in plaintext here
FORBIDDEN_TERM_HASHES: frozenset[str] = frozenset(
    {
        "5eb6dec2501f9c58cfdcf3de",
        "643da48be8c9d204d733bee1",
        "ec1ac8b3498b037da9603a26",
        "e87f171a4e1dcb6c64670b44",
        "7e33dbfeae4ea937e98e6f02",
        "464999aebf67dcb5c2a0d94d",
        "8c3afd1f4dbaf2dd26ab82cc",
        "68715a30699db5193440c023",
        "04db248bd13040d52df9ada7",
        "21abb4bd519369d615d5155d",
        "91ecbd31532b077f158d596b",
        "b5e40d6ff5fc91d6d7ab2b9c",
        "fad68de0366cdcbbba040891",
        "fdb7d5c701a3b4a9981e98fd",
        "b9d22197fa94dfab95938dba",
        "e11df7e8331afd07d750db09",
        "b27c94fbd2664b0694d6509b",
        "325484a9025ad262d1d71c4b",
    }
)

# Public repo owner GitHub URLs are explicitly allowed
ALLOWED_URL_RE = re.compile(r"(?:https?://)?github\.com/[a-zA-Z0-9._-]+", re.IGNORECASE)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._'’:/-]*[a-z0-9]|[a-z0-9]+", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-z0-9']+", re.IGNORECASE)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".stl",
        ".step",
        ".stp",
        ".3mf",
        ".bin",
        ".elf",
        ".apk",
        ".jar",
        ".zip",
        ".gz",
        ".pyc",
        ".so",
        ".db",
        ".sqlite",
        ".wav",
        ".mp3",
    }
)


def _hash24(term: str) -> str:
    return hashlib.sha256(term.encode("utf-8")).hexdigest()[:24]


def _check_forbidden_filename(rel_path: str) -> bool:
    name = Path(rel_path).name
    if name.endswith(".example"):
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in FORBIDDEN_FILE_PATTERNS)


def scan_line(line: str, extra_terms: tuple[str, ...] = ()) -> list[str]:
    """Return list of human-readable violation descriptions for a single line of text."""
    violations: list[str] = []
    sanitized = ALLOWED_URL_RE.sub("", line)

    for label, pattern in SECRET_PATTERNS:
        if pattern.search(sanitized):
            violations.append(label)

    lower = sanitized.lower().replace("’", "'")
    # Candidate single tokens (preserving dots, hyphens, underscores, slashes, apostrophes)
    candidates: set[str] = set()
    for raw_tok in _TOKEN_RE.findall(lower):
        tok = raw_tok.strip(".,;:!?\"'()[]{}<>")
        if not tok:
            continue
        candidates.add(tok)
        # Split on punctuation boundaries so sub-tokens inside URLs/paths/identifiers match too
        for sub in re.split(r"[/:\s,;()\[\]{}\"<>]+", tok):
            if sub:
                candidates.add(sub)
        if "/" in tok:
            m_home = re.search(r"/home/[a-z0-9._-]+", tok)
            if m_home:
                candidates.add(m_home.group(0))
        if "." in tok:
            for dot_part in tok.split("."):
                if dot_part:
                    candidates.add(dot_part)

    # Word unigrams and bigrams (catches multi-word terms like cities & SSIDs)
    words_with_apos = _WORD_RE.findall(lower)
    words = [re.sub(r"'s$", "", w.strip("'")) for w in words_with_apos if w.strip("'")]
    candidates.update(words)
    candidates.update(words_with_apos)
    for i in range(len(words) - 1):
        candidates.add(f"{words[i]} {words[i + 1]}")

    for cand in candidates:
        h = _hash24(cand)
        if h in FORBIDDEN_TERM_HASHES:
            violations.append(f"Forbidden personal identifier (hash:{h[:10]})")

    for term in extra_terms:
        if term and term.lower() in lower:
            violations.append(f"Forbidden denylist term ({term})")

    return sorted(set(violations))


def scan_step_header(full: Path, rel: str, extra_terms: tuple[str, ...] = ()) -> list[str]:
    """Scan ISO-10303-21 STEP HEADER section (FILE_NAME / AUTHOR) for leaked local paths or PII."""
    findings: list[str] = []
    try:
        with full.open("rb") as fh:
            head = fh.read(8192).decode("utf-8", errors="replace")
    except OSError:
        return findings
    for lineno, line in enumerate(head.splitlines(), start=1):
        for issue in scan_line(line, extra_terms=extra_terms):
            findings.append(f"{rel}:{lineno} (STEP header): {issue}")
        if line.strip().upper() == "ENDSEC;":
            break
    return findings


def scan_image_metadata(full: Path, rel: str, extra_terms: tuple[str, ...] = ()) -> list[str]:
    """Scan PNG tEXt/iTXt/zTXt chunks and JPEG APP/COM segments for leaked paths or PII."""
    findings: list[str] = []
    try:
        data = full.read_bytes()
    except OSError:
        return findings

    ext = full.suffix.lower()
    if ext == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        pos = 8
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos : pos + 4])[0]
            ctype = data[pos + 4 : pos + 8].decode("latin1")
            cdata = data[pos + 8 : pos + 8 + length]
            pos += 12 + length
            text_val = ""
            if ctype in ("tEXt", "iTXt"):
                text_val = cdata.decode("utf-8", errors="replace")
            elif ctype == "zTXt":
                nul = cdata.find(b"\x00")
                if nul != -1 and nul + 2 <= len(cdata):
                    try:
                        text_val = cdata[:nul].decode("latin1") + "=" + zlib.decompress(cdata[nul + 2 :]).decode("utf-8", errors="replace")
                    except Exception:
                        text_val = cdata[:nul].decode("latin1")
            if text_val:
                for issue in scan_line(text_val, extra_terms=extra_terms):
                    findings.append(f"{rel}:0 (PNG {ctype}): {issue}")
    elif ext in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 4 <= len(data):
            if data[pos] != 0xFF:
                break
            marker = data[pos + 1]
            if marker in (0xD9, 0xDA):
                break
            seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
            seg_data = data[pos + 4 : pos + 2 + seg_len]
            pos += 2 + seg_len
            if marker in range(0xE1, 0xF0) or marker == 0xFE:
                for raw_str in re.findall(rb"[ -~]{6,}", seg_data):
                    s = raw_str.decode("ascii", errors="ignore")
                    for issue in scan_line(s, extra_terms=extra_terms):
                        findings.append(f"{rel}:0 (JPEG {hex(marker)}): {issue}")
    return findings


def scan_stl_header(full: Path, rel: str, extra_terms: tuple[str, ...] = ()) -> list[str]:
    """Scan the 80-byte binary/ASCII STL header for leaked paths or PII."""
    findings: list[str] = []
    try:
        with full.open("rb") as fh:
            hdr = fh.read(256).split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    except OSError:
        return findings
    for issue in scan_line(hdr, extra_terms=extra_terms):
        findings.append(f"{rel}:1 (STL header): {issue}")
    return findings


def scan_tracked_files(
    repo_root: Path,
    extra_terms: tuple[str, ...] = (),
    include_untracked: bool = False,
) -> list[str]:
    findings: list[str] = []
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=str(repo_root),
        capture_output=True,
        check=True,
    )
    rel_paths = [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\x00") if p]
    if include_untracked:
        uproc = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=str(repo_root),
            capture_output=True,
            check=True,
        )
        rel_paths.extend(p.decode("utf-8", errors="replace") for p in uproc.stdout.split(b"\x00") if p)

    for rel in rel_paths:
        if _check_forbidden_filename(rel):
            findings.append(f"{rel}:0: Forbidden secret file tracked in git")
            continue

        full = repo_root / rel
        if not full.is_file():
            continue

        ext = full.suffix.lower()
        if ext in (".step", ".stp"):
            findings.extend(scan_step_header(full, rel, extra_terms=extra_terms))
            continue
        if ext == ".stl":
            findings.extend(scan_stl_header(full, rel, extra_terms=extra_terms))
            continue
        if ext in (".png", ".jpg", ".jpeg"):
            findings.extend(scan_image_metadata(full, rel, extra_terms=extra_terms))
            continue
        if ext in BINARY_EXTENSIONS:
            continue

        try:
            raw = full.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue

        text = raw.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for issue in scan_line(line, extra_terms=extra_terms):
                findings.append(f"{rel}:{lineno}: {issue}")

    return findings


def scan_git_history(repo_root: Path, extra_terms: tuple[str, ...] = ()) -> list[str]:
    findings: list[str] = []
    proc = subprocess.run(
        ["git", "log", "--all", "-p", "--no-color"],
        cwd=str(repo_root),
        capture_output=True,
        check=True,
    )
    current_commit = "unknown"
    current_file = "unknown"
    line_num = 0

    for raw_line in proc.stdout.splitlines():
        line = raw_line.decode("utf-8", errors="replace")
        if line.startswith("commit "):
            current_commit = line.split()[1][:10]
            continue
        if line.startswith("+++ b/"):
            current_file = line[6:]
            if _check_forbidden_filename(current_file):
                findings.append(f"git:{current_commit} {current_file}:0: Forbidden secret file in git history")
            continue
        if line.startswith("@@ "):
            m = re.search(r"\+(\d+)", line)
            line_num = int(m.group(1)) - 1 if m else 0
            continue
        if line.startswith("+") and not line.startswith("+++"):
            line_num += 1
            for issue in scan_line(line[1:], extra_terms=extra_terms):
                findings.append(f"git:{current_commit} {current_file}:{line_num}: {issue}")
        elif not line.startswith("-"):
            line_num += 1

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan Lyra Charm tracked files (and optionally git history) for secrets and PII.")
    parser.add_argument("--git-history", action="store_true", help="Also scan all commits via `git log -p`.")
    parser.add_argument("--include-untracked", action="store_true", help="Also scan untracked non-ignored files.")
    parser.add_argument("--repo", default=str(REPO_ROOT), help="Path to git repository root.")
    parser.add_argument("--denylist", default="", help="Optional newline-delimited file of additional forbidden strings.")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    extra_terms: tuple[str, ...] = ()
    if args.denylist:
        dl_path = Path(args.denylist)
        if dl_path.is_file():
            extra_terms = tuple(ln.strip() for ln in dl_path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#"))

    findings = scan_tracked_files(repo, extra_terms=extra_terms, include_untracked=args.include_untracked)
    if args.git_history:
        findings.extend(scan_git_history(repo, extra_terms=extra_terms))

    if findings:
        print(f"FAILED: Found {len(findings)} secret/PII violation(s):", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1

    scope = "tracked files + full git history" if args.git_history else "tracked files"
    print(f"OK: Zero secrets or PII found across {scope}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
