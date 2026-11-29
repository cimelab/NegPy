"""Virtual copies: more Film Strip frames that show one scan, each with its own edit.

A copy's identity is its source's hash suffixed ``#copy:<n>``, like a half-frame's ``#N``,
so every hash-keyed store (edits, history, marks, thumbnails) treats it as its own frame.
No file records a copy: the store maps each source hash to its copy numbers.
"""

from typing import Any, Dict, List

from negpy.kernel.system.i18n import tr

STORE_KEY = "virtual_copies"
COPY_SEP = "#copy:"


def copy_hash(from_hash: str, number: int) -> str:
    return f"{from_hash}{COPY_SEP}{number}"


def copy_number(file_hash: str) -> int:
    """The copy number in *file_hash*, or 0 when it is no virtual copy."""
    idx = (file_hash or "").find(COPY_SEP)
    if idx == -1:
        return 0
    digits = ""
    for ch in file_hash[idx + len(COPY_SEP) :]:
        if not ch.isdigit():
            break
        digits += ch
    return int(digits) if digits else 0


def source_hash(file_hash: str) -> str:
    """*file_hash* without its ``#copy:<n>`` suffix and anything after it (a roll fork)."""
    idx = (file_hash or "").find(COPY_SEP)
    return file_hash[:idx] if idx != -1 else file_hash


def is_copy(asset: Dict[str, Any]) -> bool:
    return bool(asset.get("copy")) or COPY_SEP in (asset.get("hash") or "")


def copy_name(name: str, number: int) -> str:
    return tr("{name} (Copy {number})", name=name, number=number)


def _read(repo: Any) -> Dict[str, List[int]]:
    saved = repo.get_global_setting(STORE_KEY, default=None)
    if not isinstance(saved, dict):
        return {}
    return {str(k): sorted({int(n) for n in v if int(n) > 0}) for k, v in saved.items() if isinstance(v, list)}


def copies_of(repo: Any, from_hash: str) -> List[int]:
    return _read(repo).get(from_hash, [])


def add_copy(repo: Any, from_hash: str) -> int:
    """Register one more copy of *from_hash* and return its number. A number is never reused
    while a higher one exists, so an edit left by a removed copy cannot come back."""
    store = _read(repo)
    numbers = store.get(from_hash, [])
    number = (max(numbers) if numbers else 0) + 1
    store[from_hash] = [*numbers, number]
    repo.save_global_setting(STORE_KEY, store)
    return number


def remove_copy(repo: Any, from_hash: str, number: int) -> None:
    store = _read(repo)
    numbers = [n for n in store.get(from_hash, []) if n != number]
    if numbers:
        store[from_hash] = numbers
    else:
        store.pop(from_hash, None)
    repo.save_global_setting(STORE_KEY, store)


def make_copy_asset(asset: Dict[str, Any], from_hash: str, number: int) -> Dict[str, Any]:
    """The Film Strip entry of copy *number* of *asset*. Marks start clear: each copy keeps its own."""
    source_name = asset.get("source_name") or asset["name"]
    return {
        **asset,
        "name": copy_name(source_name, number),
        "source_name": source_name,
        "hash": copy_hash(from_hash, number),
        "legacy_hash": "",
        "copy": number,
        "keeper": False,
        "excluded": False,
    }


def with_copies(repo: Any, assets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """*assets* with each source's copies placed right after it. Reads source hashes before any
    roll fork rewrites them, because a copy belongs to the scan, not to one roll."""
    store = _read(repo)
    if not store:
        return assets
    out: List[Dict[str, Any]] = []
    for a in assets:
        out.append(a)
        if is_copy(a):
            continue
        for number in store.get(a.get("hash") or "", []):
            out.append(make_copy_asset(a, a["hash"], number))
    return out
