"""The functions behind the window.

Every function takes plain JSON values (paths, page ranges, passwords) and
returns a JSON-ready dict, so the same code serves the desktop window
(pywebview) and the browser fallback (a local HTTP server). Nothing here
touches the network.

Safety rules kept by every function that writes:
- an input file is never modified, overwritten or deleted;
- an existing file is never replaced unless ``overwrite`` is true, which the
  page sends only for a path the person picked in a native save dialog;
- by default the result is written next to the input as ``name.something.pdf``,
  with `` (2)``, `` (3)``, ... added when that name is taken.
"""

from __future__ import annotations

import io
import os
import re
from datetime import datetime

import pypdf
from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError, FileNotDecryptedError, PdfReadError

MAX_FILE_BYTES = 1024 * 1024 * 1024  # 1 GB per input file
MAX_FILES = 200                       # files in one merge
MAX_PAGES_OUT = 20000                 # pages in one output file
MAX_SPLIT_FILES = 2000                # files written by "one file per page"
MAX_RANGE_TEXT = 2000
ANGLES = (90, 180, 270)


class UserError(ValueError):
    """A message meant for the person using the app.

    ``data`` is merged into the error reply, e.g. ``{"needs_password": path}``
    so the page can ask for the password of that file.
    """

    def __init__(self, message: str, **data) -> None:
        super().__init__(message)
        self.data = data


# -- page ranges ---------------------------------------------------------------

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_DASHES = re.compile("[‐-―−]")
_ITEM = re.compile(r"^(\d+)?\s*(-)?\s*(\d+)?$")


def parse_ranges(text: str, page_count: int) -> list:
    """Turn ``"1-3, 5, 8-"`` into 0-based page indexes, in the order typed.

    Users count pages from 1. Accepted items: ``5``, ``2-4``, ``8-`` (to the
    last page) and ``-3`` (from the first page). Items are separated by commas
    (``,`` or the Arabic ``،``); Arabic-Indic digits and typographic dashes are
    accepted. A page listed twice appears twice. Anything else, a page 0, a page
    past the end or a backwards range such as ``5-3`` is a ``UserError``.
    """
    if not isinstance(text, str):
        raise UserError("type the pages, for example 1-3, 5, 8-")
    if len(text) > MAX_RANGE_TEXT:
        raise UserError("the list of pages is too long")
    if not isinstance(page_count, int) or page_count < 1:
        raise UserError("the file has no pages")
    norm = _DASHES.sub("-", text.translate(_DIGITS)).replace("،", ",")
    if not norm.strip():
        raise UserError("type the pages, for example 1-3, 5, 8-")
    out: list = []
    for raw in norm.split(","):
        item = raw.strip()
        if not item:
            raise UserError("there is an empty item between commas")
        m = _ITEM.match(item)
        if not m or not (m.group(1) or m.group(3)) or (m.group(2) is None and m.group(3)):
            raise UserError(f"“{raw.strip()}” is not a page number or a range like 2-5")
        a, dash, b = m.groups()
        if dash is None:
            first = last = int(a)
        else:
            first = int(a) if a else 1
            last = int(b) if b else page_count
        for n in (first, last):
            if n < 1:
                raise UserError("pages are numbered from 1")
            if n > page_count:
                raise UserError(f"page {n} is past the end: the file has "
                                f"{page_count} page{'s' if page_count != 1 else ''}")
        if first > last:
            raise UserError(f"“{item}” runs backwards; write {last}-{first}")
        out.extend(range(first - 1, last))
        if len(out) > MAX_PAGES_OUT:
            raise UserError(f"at most {MAX_PAGES_OUT:,} pages at a time")
    return out


def describe_pages(indexes) -> str:
    """``[0, 1, 2, 4]`` -> ``"1-3, 5"`` (1-based, in the given order)."""
    parts, i, idx = [], 0, list(indexes)
    while i < len(idx):
        j = i
        while j + 1 < len(idx) and idx[j + 1] == idx[j] + 1:
            j += 1
        parts.append(str(idx[i] + 1) if i == j else f"{idx[i] + 1}-{idx[j] + 1}")
        i = j + 1
    return ", ".join(parts)


def check_ranges(text: str, page_count: int) -> dict:
    pages = parse_ranges(text, page_count)
    return {"count": len(pages), "pages": describe_pages(pages)}


# -- reading -------------------------------------------------------------------

def _name(path: str) -> str:
    return os.path.basename(path) or path


def _check_input(path) -> str:
    if not isinstance(path, str) or not path.strip():
        raise UserError("choose a PDF file first")
    path = os.path.abspath(os.path.expanduser(path.strip().strip('"')))
    if not os.path.exists(path):
        raise UserError(f"file not found: {path}")
    if os.path.isdir(path):
        raise UserError(f"this is a folder, not a PDF file: {path}")
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise UserError(f"{_name(path)} is larger than 1 GB")
    return path


def _open(path, password: str = "") -> tuple:
    """Read a PDF into memory. Returns ``(reader, path, protected)``.

    ``protected`` is true when the file needed a password to open. An
    encrypted file that opens with an empty password (owner restrictions
    only) is opened without asking. Passwords are used only to open the file;
    nothing is guessed and nothing is stored.
    """
    path = _check_input(path)
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise UserError(f"could not read {_name(path)}: {exc.strerror or exc}") from None
    if b"%PDF" not in data[:1024]:
        raise UserError(f"{_name(path)} is not a PDF file")
    try:
        reader = PdfReader(io.BytesIO(data))
        protected = False
        if reader.is_encrypted:
            if reader.decrypt("") == 0:
                protected = True
                if not password:
                    raise UserError(f"{_name(path)} is protected by a password. Type the password "
                                    "to open it.", needs_password=path)
                if reader.decrypt(password) == 0:
                    raise UserError(f"the password for {_name(path)} is not correct",
                                    needs_password=path, wrong_password=True)
        len(reader.pages)  # parse the page tree now, so damage shows up here
    except UserError:
        raise
    except DependencyError:
        raise UserError(f"{_name(path)} uses an encryption this build cannot open") from None
    except FileNotDecryptedError:
        raise UserError(f"{_name(path)} is protected by a password", needs_password=path) from None
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise UserError(f"{_name(path)} could not be read as a PDF ({exc})") from None
    return reader, path, protected


def _pt_to_mm(v: float) -> float:
    return v * 25.4 / 72


_PAPER = {(210, 297): "A4", (297, 420): "A3", (148, 210): "A5", (216, 279): "Letter",
          (216, 356): "Legal", (279, 432): "Tabloid", (176, 250): "B5"}


def _size(page) -> dict:
    box = page.mediabox
    w, h = float(box.width), float(box.height)
    if (page.rotation or 0) % 180 == 90:
        w, h = h, w
    wm, hm = round(_pt_to_mm(w)), round(_pt_to_mm(h))
    name = ""
    for (a, b), label in _PAPER.items():
        if abs(min(wm, hm) - a) <= 2 and abs(max(wm, hm) - b) <= 2:
            name = f"{label} {'landscape' if wm > hm else 'portrait'}"
    return {"w_pt": round(w, 1), "h_pt": round(h, 1), "w_mm": wm, "h_mm": hm, "name": name}


def _size_label(s: dict) -> str:
    return f"{s['w_mm']} × {s['h_mm']} mm" + (f" ({s['name']})" if s["name"] else "")


def inspect(path, password: str = "") -> dict:
    """What the file list shows after a file is picked."""
    reader, path, protected = _open(path, password)
    return {
        "path": path,
        "name": _name(path),
        "folder": os.path.dirname(path),
        "pages": len(reader.pages),
        "bytes": os.path.getsize(path),
        "encrypted": bool(reader.is_encrypted),
        "protected": protected,
    }


# -- writing -------------------------------------------------------------------

def _free_path(folder: str, stem: str, tag: str, ext: str = ".pdf") -> str:
    base = os.path.join(folder, f"{stem}.{tag}")
    path, n = base + ext, 2
    while os.path.exists(path):
        path = f"{base} ({n}){ext}"
        n += 1
    return path


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _target(out_path, inputs: list, tag: str, overwrite: bool) -> str:
    """Where to write. Default: next to the first input, ``stem.tag.pdf``."""
    if not out_path or not str(out_path).strip():
        first = inputs[0]
        stem = os.path.splitext(_name(first))[0]
        return _free_path(os.path.dirname(first), stem, tag)
    out = os.path.abspath(os.path.expanduser(str(out_path).strip().strip('"')))
    if not out.lower().endswith(".pdf"):
        out += ".pdf"
    folder = os.path.dirname(out)
    if not os.path.isdir(folder):
        raise UserError(f"the folder does not exist: {folder}")
    if os.path.isdir(out):
        raise UserError(f"this is a folder: {out}")
    for p in inputs:
        if _same_file(out, p):
            raise UserError("the new file cannot replace one of the files it is made from; "
                            "choose another name")
    if os.path.exists(out) and not overwrite:
        raise UserError(f"a file with this name already exists: {out}")
    return out


def _drop_unreferenced(writer: PdfWriter) -> None:
    """Leave out objects nothing points to any more (deleted pages, removed metadata)."""
    try:
        writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
    except TypeError:  # pypdf 5 and 6 name the arguments differently
        writer.compress_identical_objects(remove_identicals=False, remove_orphans=True)


def _write(writer: PdfWriter, out: str, overwrite: bool) -> int:
    buf = io.BytesIO()
    writer.write(buf)
    data = buf.getvalue()
    try:
        with open(out, "wb" if overwrite else "xb") as fh:
            fh.write(data)
    except FileExistsError:
        raise UserError(f"a file with this name already exists: {out}") from None
    except OSError as exc:
        raise UserError(f"could not save {out}: {exc.strerror or exc}") from None
    return len(data)


def _done(out: str, pages: int, size: int, protected: bool, **extra) -> dict:
    r = {"path": out, "name": _name(out), "folder": os.path.dirname(out),
         "pages": pages, "bytes": size, "password_removed": protected}
    r.update(extra)
    return r


# -- 1. merge ------------------------------------------------------------------

def merge(items, out_path: str = "", overwrite: bool = False) -> dict:
    """Join PDFs in the given order. ``items``: ``[[path, password], ...]``."""
    if not isinstance(items, list) or len(items) < 2:
        raise UserError("choose at least two PDF files to merge")
    if len(items) > MAX_FILES:
        raise UserError(f"at most {MAX_FILES} files at a time")
    readers, paths, protected = [], [], False
    for item in items:
        if isinstance(item, str):
            item = [item, ""]
        if not isinstance(item, list) or not item:
            raise UserError("bad file list")
        reader, path, prot = _open(item[0], item[1] if len(item) > 1 else "")
        readers.append(reader)
        paths.append(path)
        protected = protected or prot
    total = sum(len(r.pages) for r in readers)
    if total > MAX_PAGES_OUT:
        raise UserError(f"the result would have {total:,} pages; at most {MAX_PAGES_OUT:,}")
    out = _target(out_path, paths, "merged", overwrite)
    writer = PdfWriter()
    for reader in readers:
        writer.append(reader)
    size = _write(writer, out, overwrite)
    return _done(out, total, size, protected, files=len(paths))


# -- 2. split / extract --------------------------------------------------------

def extract(path, password: str, ranges: str, out_path: str = "", overwrite: bool = False) -> dict:
    """Save the pages in ``ranges`` (in that order) as one new PDF."""
    reader, path, protected = _open(path, password)
    pages = parse_ranges(ranges, len(reader.pages))
    out = _target(out_path, [path], "pages", overwrite)
    writer = PdfWriter()
    for i in pages:
        writer.add_page(reader.pages[i])
    size = _write(writer, out, overwrite)
    return _done(out, len(pages), size, protected, selected=describe_pages(pages))


def split_pages(path, password: str, ranges: str = "", folder: str = "") -> dict:
    """One PDF per page: ``stem.p001.pdf``, ... for the pages in ``ranges``
    (all pages when empty), into ``folder`` or a new folder ``stem.pages``
    next to the input. Refuses before writing if any target name exists."""
    reader, path, protected = _open(path, password)
    count = len(reader.pages)
    pages = parse_ranges(ranges, count) if (ranges or "").strip() else list(range(count))
    pages = list(dict.fromkeys(pages))  # one file per page, even if listed twice
    if len(pages) > MAX_SPLIT_FILES:
        raise UserError(f"at most {MAX_SPLIT_FILES:,} files at a time")
    stem = os.path.splitext(_name(path))[0]
    width = max(3, len(str(count)))
    if folder and str(folder).strip():
        target = os.path.abspath(os.path.expanduser(str(folder).strip().strip('"')))
        if not os.path.isdir(target):
            raise UserError(f"the folder does not exist: {target}")
        created = False
    else:
        parent = os.path.dirname(path)
        target, n = os.path.join(parent, f"{stem}.pages"), 2
        while os.path.exists(target):
            target = os.path.join(parent, f"{stem}.pages ({n})")
            n += 1
        created = True
    names = [os.path.join(target, f"{stem}.p{i + 1:0{width}d}.pdf") for i in pages]
    taken = [n for n in names if os.path.exists(n)]
    if taken:
        raise UserError(f"{len(taken)} file(s) with these names already exist in that folder, "
                        f"for example {_name(taken[0])}; choose another folder")
    if created:
        try:
            os.mkdir(target)
        except OSError as exc:
            raise UserError(f"could not create the folder {target}: {exc.strerror or exc}") from None
    written = 0
    for i, out in zip(pages, names):
        writer = PdfWriter()
        writer.add_page(reader.pages[i])
        written += _write(writer, out, False)
    return {"folder": target, "files": len(names), "first": _name(names[0]),
            "last": _name(names[-1]), "bytes": written, "created_folder": created,
            "password_removed": protected}


# -- 3. rotate and delete ------------------------------------------------------

def rotate_delete(path, password: str, rotate: str = "", angle: int = 90, delete: str = "",
                  out_path: str = "", overwrite: bool = False) -> dict:
    """Rotate the pages in ``rotate`` clockwise by ``angle`` and remove the
    pages in ``delete``; save as a new PDF. Either list may be empty."""
    reader, path, protected = _open(path, password)
    count = len(reader.pages)
    rot = set(parse_ranges(rotate, count)) if (rotate or "").strip() else set()
    dele = set(parse_ranges(delete, count)) if (delete or "").strip() else set()
    if not rot and not dele:
        raise UserError("type the pages to rotate or to delete")
    try:
        angle = int(angle)
    except (TypeError, ValueError):
        angle = 0
    if rot and angle not in ANGLES:
        raise UserError("rotate by 90, 180 or 270 degrees")
    if len(dele) >= count:
        raise UserError("this would delete every page; a PDF needs at least one")
    out = _target(out_path, [path], "edited", overwrite)
    writer = PdfWriter(clone_from=reader)
    for i in sorted(rot - dele):
        writer.pages[i].rotate(angle)
    for i in sorted(dele, reverse=True):
        writer.remove_page(i)
    if dele:  # do not carry the deleted pages along as unreferenced objects
        _drop_unreferenced(writer)
    size = _write(writer, out, overwrite)
    return _done(out, count - len(dele), size, protected,
                 rotated=describe_pages(sorted(rot - dele)), deleted=describe_pages(sorted(dele)))


# -- 4. info and clean ---------------------------------------------------------

_INFO_KEYS = [("/Title", "Title"), ("/Author", "Author"), ("/Subject", "Subject"),
              ("/Keywords", "Keywords"), ("/Creator", "Creator (made with)"),
              ("/Producer", "Producer (converted with)"), ("/CreationDate", "Created"),
              ("/ModDate", "Modified"), ("/Trapped", "Trapped")]


def _pdf_date(value) -> str:
    """``D:20240131120000+02'00'`` -> ``2024-01-31 12:00:00 +02:00``; else as is."""
    s = str(value)
    m = re.match(r"^D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?([Zz]|[+-]\d{2}'?\d{2}'?)?", s)
    if not m:
        return s
    y, mo, d, h, mi, se, tz = m.groups()
    out = f"{y}-{mo or '01'}-{d or '01'}"
    if h:
        out += f" {h}:{mi or '00'}:{se or '00'}"
    if tz:
        out += " UTC" if tz in "Zz" else f" {tz[:3]}:{tz.replace(chr(39), '')[3:5]}"
    return out


def _text(value, limit: int = 2000) -> str:
    s = str(value)
    return s if len(s) <= limit else s[:limit] + "…"


def info(path, password: str = "") -> dict:
    reader, path, protected = _open(path, password)
    pages = reader.pages
    sizes: dict = {}
    for n, page in enumerate(pages, 1):
        try:
            s = _size(page)
        except Exception:  # a broken page box should not hide the rest
            continue
        label = _size_label(s)
        entry = sizes.setdefault(label, {"size": label, "count": 0, "first": n})
        entry["count"] += 1
    meta, other = [], []
    raw = reader.metadata or {}
    for key, label in _INFO_KEYS:
        if key in raw and raw[key] not in (None, ""):
            v = raw[key]
            meta.append([label, _pdf_date(v) if key.endswith("Date") else _text(v)])
    for key in raw:
        if key not in dict(_INFO_KEYS):
            other.append([str(key).lstrip("/"), _text(raw[key])])
    xmp = None
    try:
        xmp_obj = reader.xmp_metadata
    except Exception:
        xmp_obj = None
    if xmp_obj is not None:
        xmp = {}
        for attr, label in (("dc_title", "Title"), ("dc_creator", "Creator"),
                            ("xmp_creator_tool", "Creator tool"), ("pdf_producer", "Producer"),
                            ("xmp_create_date", "Created"), ("xmp_modify_date", "Modified")):
            try:
                v = getattr(xmp_obj, attr)
            except Exception:
                continue
            if isinstance(v, dict):
                v = "; ".join(str(x) for x in v.values())
            elif isinstance(v, (list, tuple)):
                v = "; ".join(str(x) for x in v)
            elif isinstance(v, datetime):
                v = v.isoformat(sep=" ")
            if v:
                xmp[label] = _text(v)
    return {
        "path": path,
        "name": _name(path),
        "bytes": os.path.getsize(path),
        "version": (reader.pdf_header or "").replace("%PDF-", ""),
        "pages": len(pages),
        "sizes": list(sizes.values()),
        "encrypted": bool(reader.is_encrypted),
        "protected": protected,
        "metadata": meta,
        "other_metadata": other,
        "has_info": bool(raw),
        "has_xmp": xmp_obj is not None,
        "xmp": xmp or {},
    }


def clean(path, password: str = "", out_path: str = "", overwrite: bool = False) -> dict:
    """Save a copy without the document information dictionary and without
    XMP metadata (on the document and on its pages). Page content, comments,
    form fields and attachments are left as they are."""
    reader, path, protected = _open(path, password)
    out = _target(out_path, [path], "clean", overwrite)
    raw = reader.metadata or {}
    removed = [str(k).lstrip("/") for k in raw]
    writer = PdfWriter(clone_from=reader)
    writer.metadata = None
    had_xmp = "/Metadata" in writer._root_object
    if had_xmp:
        del writer._root_object["/Metadata"]
    page_xmp = 0
    for page in writer.pages:
        if "/Metadata" in page:
            del page["/Metadata"]
            page_xmp += 1
    # the removed objects would otherwise still be written, unreferenced
    _drop_unreferenced(writer)
    size = _write(writer, out, overwrite)
    check = PdfReader(out)
    left = bool(check.metadata) or "/Metadata" in check.trailer["/Root"]
    return _done(out, len(reader.pages), size, protected, removed=removed, had_xmp=had_xmp,
                 page_xmp=page_xmp, verified=not left)


# -- dispatch ------------------------------------------------------------------

def versions() -> dict:
    from . import __version__
    return {"leafpress": __version__, "pypdf": pypdf.__version__}


class Api:
    def __init__(self) -> None:
        self._table = {
            "inspect": inspect,
            "check_ranges": check_ranges,
            "merge": merge,
            "extract": extract,
            "split_pages": split_pages,
            "rotate_delete": rotate_delete,
            "info": info,
            "clean": clean,
            "versions": versions,
        }

    def dispatch(self, name: str, args) -> dict:
        """Run one call; errors come back as ``{"error": message, ...}``."""
        fn = self._table.get(name)
        if fn is None:
            return {"error": f"unknown call {name!r}"}
        if not isinstance(args, list):
            return {"error": "arguments must be a list"}
        try:
            return {"result": fn(*args)}
        except UserError as exc:
            out = {"error": str(exc)}
            out.update(exc.data)
            return out
        except TypeError as exc:
            return {"error": f"bad arguments for {name}: {exc}"}
        except Exception as exc:  # a library bug must not close the window
            return {"error": f"{type(exc).__name__}: {exc}"}
