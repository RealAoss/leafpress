import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from pypdf import PdfReader, PdfWriter  # noqa: E402
from pypdf.generic import DecodedStreamObject, NameObject  # noqa: E402

from leafpress import api  # noqa: E402
from leafpress.app import make_server  # noqa: E402

logging.getLogger("pypdf").setLevel(logging.ERROR)  # broken test files are on purpose

A4 = (595.28, 841.89)
LETTER = (612, 792)
PASSWORD = "test-password-123"
XMP = b"""<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:creator><rdf:Seq><rdf:li>Example Author</rdf:li></rdf:Seq></dc:creator>
</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>"""


def make_pdf(path, sizes, meta=None, password=None, xmp=False, algorithm="AES-128"):
    """A PDF with one blank page per size; page n is tagged by its width n*10."""
    w = PdfWriter()
    for s in sizes:
        w.add_blank_page(*s)
    if meta is not None:
        w.add_metadata(meta)
    if xmp:
        s = DecodedStreamObject()
        s.set_data(XMP)
        s.update({NameObject("/Type"): NameObject("/Metadata"), NameObject("/Subtype"): NameObject("/XML")})
        w._root_object[NameObject("/Metadata")] = w._add_object(s)
    if password is not None:
        w.encrypt(password, algorithm=algorithm)
    with open(path, "wb") as fh:
        w.write(fh)
    return path


def widths(path, password=None):
    r = PdfReader(path)
    if password:
        r.decrypt(password)
    return [round(float(p.mediabox.width)) for p in r.pages]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="leafpress test ")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def p(self, *parts):
        return os.path.join(self.dir, *parts)

    def numbered(self, name, n, **kw):
        """n pages whose widths are 10, 20, ... so the order can be checked."""
        return make_pdf(self.p(name), [(10 * (i + 1), 100) for i in range(n)], **kw)

    def snapshot(self, path):
        with open(path, "rb") as fh:
            return fh.read()


class InspectTests(Base):
    def test_pages_and_arabic_name(self):
        path = self.numbered("عقد الإيجار.pdf", 3)
        r = api.inspect(path)
        self.assertEqual((r["name"], r["pages"], r["encrypted"], r["protected"]), ("عقد الإيجار.pdf", 3, False, False))

    def test_missing_and_not_pdf(self):
        with self.assertRaisesRegex(api.UserError, "not found"):
            api.inspect(self.p("nope.pdf"))
        with self.assertRaisesRegex(api.UserError, "choose a PDF"):
            api.inspect("")
        with self.assertRaisesRegex(api.UserError, "folder"):
            api.inspect(self.dir)
        txt = self.p("x.pdf")
        with open(txt, "w") as fh:
            fh.write("hello")
        with self.assertRaisesRegex(api.UserError, "not a PDF"):
            api.inspect(txt)
        with open(txt, "wb") as fh:
            fh.write(b"%PDF-1.7\n garbage")
        with self.assertRaisesRegex(api.UserError, "could not be read"):
            api.inspect(txt)

    def test_password_is_asked_not_guessed(self):
        path = self.numbered("locked.pdf", 2, password=PASSWORD)
        with self.assertRaises(api.UserError) as ctx:
            api.inspect(path)
        self.assertEqual(ctx.exception.data["needs_password"], path)
        self.assertIn("protected by a password", str(ctx.exception))
        with self.assertRaises(api.UserError) as ctx:
            api.inspect(path, "wrong")
        self.assertTrue(ctx.exception.data["wrong_password"])
        self.assertIn("not correct", str(ctx.exception))
        r = api.inspect(path, PASSWORD)
        self.assertEqual((r["pages"], r["encrypted"], r["protected"]), (2, True, True))

    def test_rc4_and_aes256(self):
        for algo in ("RC4-128", "AES-256"):
            with self.subTest(algo=algo):
                path = self.numbered(f"{algo}.pdf", 1, password=PASSWORD, algorithm=algo)
                self.assertEqual(api.inspect(path, PASSWORD)["pages"], 1)

    def test_owner_only_encryption_opens_without_asking(self):
        path = self.p("owner.pdf")
        w = PdfWriter()
        w.add_blank_page(100, 100)
        w.encrypt(user_password="", owner_password="owner-secret", algorithm="AES-128")
        with open(path, "wb") as fh:
            w.write(fh)
        r = api.inspect(path)
        self.assertEqual((r["encrypted"], r["protected"]), (True, False))


class MergeTests(Base):
    def test_merge_in_order_next_to_first(self):
        a = self.numbered("a.pdf", 2)
        b = make_pdf(self.p("b b.pdf"), [(500, 100)])
        before = self.snapshot(a)
        r = api.merge([[b, ""], [a, ""]])
        self.assertEqual(r["path"], self.p("b b.merged.pdf"))
        self.assertEqual((r["pages"], r["files"]), (3, 2))
        self.assertEqual(widths(r["path"]), [500, 10, 20])
        self.assertEqual(self.snapshot(a), before)
        # a second run does not replace the first result
        r2 = api.merge([a, b])
        self.assertEqual(r2["path"], self.p("a.merged.pdf"))
        r3 = api.merge([a, b])
        self.assertEqual(r3["path"], self.p("a.merged (2).pdf"))

    def test_merge_with_a_locked_file(self):
        a = self.numbered("a.pdf", 1)
        locked = self.numbered("locked.pdf", 2, password=PASSWORD)
        with self.assertRaises(api.UserError) as ctx:
            api.merge([[a, ""], [locked, ""]])
        self.assertEqual(ctx.exception.data["needs_password"], locked)
        r = api.merge([[a, ""], [locked, PASSWORD]], self.p("out.pdf"))
        self.assertEqual(widths(r["path"]), [10, 10, 20])
        self.assertTrue(r["password_removed"])
        self.assertFalse(PdfReader(r["path"]).is_encrypted)

    def test_needs_two_files(self):
        a = self.numbered("a.pdf", 1)
        with self.assertRaisesRegex(api.UserError, "at least two"):
            api.merge([[a, ""]])
        with self.assertRaisesRegex(api.UserError, "at least two"):
            api.merge("a.pdf")

    def test_output_rules(self):
        a = self.numbered("a.pdf", 1)
        b = self.numbered("b.pdf", 1)
        with self.assertRaisesRegex(api.UserError, "cannot replace"):
            api.merge([a, b], a, True)
        existing = make_pdf(self.p("taken.pdf"), [(1, 1)])
        with self.assertRaisesRegex(api.UserError, "already exists"):
            api.merge([a, b], existing)
        r = api.merge([a, b], existing, True)  # picked in a save dialog
        self.assertEqual(widths(r["path"]), [10, 10])
        r = api.merge([a, b], self.p("no extension"))
        self.assertTrue(r["path"].endswith("no extension.pdf"))
        with self.assertRaisesRegex(api.UserError, "folder does not exist"):
            api.merge([a, b], self.p("missing", "x.pdf"))


class SplitTests(Base):
    def test_extract(self):
        src = self.numbered("report.pdf", 10)
        r = api.extract(src, "", "1-3, 5, 8-")
        self.assertEqual(r["path"], self.p("report.pages.pdf"))
        self.assertEqual(widths(r["path"]), [10, 20, 30, 50, 80, 90, 100])
        self.assertEqual(r["selected"], "1-3, 5, 8-10")
        r = api.extract(src, "", "3, 1")
        self.assertEqual(widths(r["path"]), [30, 10])

    def test_extract_bad_range_writes_nothing(self):
        src = self.numbered("report.pdf", 4)
        with self.assertRaisesRegex(api.UserError, "page 5 is past the end"):
            api.extract(src, "", "2-5")
        self.assertEqual(sorted(os.listdir(self.dir)), ["report.pdf"])

    def test_one_file_per_page_new_folder(self):
        src = self.numbered("ملف.pdf", 3)
        r = api.split_pages(src, "", "")
        self.assertEqual(r["folder"], self.p("ملف.pages"))
        self.assertTrue(r["created_folder"])
        self.assertEqual(sorted(os.listdir(r["folder"])), ["ملف.p001.pdf", "ملف.p002.pdf", "ملف.p003.pdf"])
        self.assertEqual(widths(os.path.join(r["folder"], "ملف.p002.pdf")), [20])
        r2 = api.split_pages(src, "", "2")
        self.assertEqual(r2["folder"], self.p("ملف.pages (2)"))
        self.assertEqual(os.listdir(r2["folder"]), ["ملف.p002.pdf"])

    def test_one_file_per_page_chosen_folder_refuses_existing(self):
        src = self.numbered("doc.pdf", 3)
        out = self.p("out dir")
        os.mkdir(out)
        r = api.split_pages(src, "", "1-2, 2", out)
        self.assertEqual((r["files"], r["created_folder"]), (2, False))
        with self.assertRaisesRegex(api.UserError, "already exist"):
            api.split_pages(src, "", "", out)
        self.assertEqual(sorted(os.listdir(out)), ["doc.p001.pdf", "doc.p002.pdf"])  # nothing half-written
        with self.assertRaisesRegex(api.UserError, "does not exist"):
            api.split_pages(src, "", "", self.p("nope"))


class RotateDeleteTests(Base):
    def test_rotate_and_delete(self):
        src = self.numbered("scan.pdf", 5)
        before = self.snapshot(src)
        r = api.rotate_delete(src, "", "1, 3", 270, "2, 5")
        self.assertEqual(r["path"], self.p("scan.edited.pdf"))
        out = PdfReader(r["path"])
        self.assertEqual([round(float(p.mediabox.width)) for p in out.pages], [10, 30, 40])
        self.assertEqual([p.rotation for p in out.pages], [270, 270, 0])
        self.assertEqual((r["pages"], r["rotated"], r["deleted"]), (3, "1, 3", "2, 5"))
        self.assertEqual(self.snapshot(src), before)

    def test_rotation_adds_to_existing(self):
        src = self.numbered("s.pdf", 1)
        once = api.rotate_delete(src, "", "1", 90)["path"]
        twice = api.rotate_delete(once, "", "1", 180)["path"]
        self.assertEqual(PdfReader(twice).pages[0].rotation, 270)

    def test_errors(self):
        src = self.numbered("s.pdf", 3)
        with self.assertRaisesRegex(api.UserError, "rotate or to delete"):
            api.rotate_delete(src, "", "", 90, "")
        with self.assertRaisesRegex(api.UserError, "90, 180 or 270"):
            api.rotate_delete(src, "", "1", 45)
        with self.assertRaisesRegex(api.UserError, "every page"):
            api.rotate_delete(src, "", "", 90, "1-")
        with self.assertRaisesRegex(api.UserError, "backwards"):
            api.rotate_delete(src, "", "3-1", 90)

    def test_deleted_page_content_is_gone(self):
        src = self.p("c.pdf")
        w = PdfWriter()
        for tag in (b"KEEP-ONE", b"SECRET-TWO"):
            page = w.add_blank_page(100, 100)
            s = DecodedStreamObject()
            s.set_data(b"% " + tag + b"\n")
            page[NameObject("/Contents")] = w._add_object(s)
        with open(src, "wb") as fh:
            w.write(fh)
        r = api.rotate_delete(src, "", "", 90, "2")
        data = self.snapshot(r["path"])
        self.assertIn(b"KEEP-ONE", data)
        self.assertNotIn(b"SECRET-TWO", data)

    def test_keeps_metadata(self):
        src = make_pdf(self.p("m.pdf"), [A4, A4], meta={"/Title": "Keep me"})
        r = api.rotate_delete(src, "", "", 90, "1")
        self.assertEqual(PdfReader(r["path"]).metadata["/Title"], "Keep me")


class InfoCleanTests(Base):
    META = {"/Title": "Quarterly report", "/Author": "Example Author", "/Producer": "Example Writer 1.0",
            "/CreationDate": "D:20240131120500+02'00'", "/Company": "Example Co"}

    def test_info(self):
        src = make_pdf(self.p("info.pdf"), [A4, A4, LETTER, (842, 595)], meta=self.META, xmp=True)
        r = api.info(src)
        self.assertEqual(r["pages"], 4)
        self.assertEqual([(s["size"], s["count"], s["first"]) for s in r["sizes"]],
                         [("210 × 297 mm (A4 portrait)", 2, 1), ("216 × 279 mm (Letter portrait)", 1, 3),
                          ("297 × 210 mm (A4 landscape)", 1, 4)])
        meta = dict(r["metadata"])
        self.assertEqual(meta["Title"], "Quarterly report")
        self.assertEqual(meta["Author"], "Example Author")
        self.assertEqual(meta["Created"], "2024-01-31 12:05:00 +02:00")
        self.assertIn(["Company", "Example Co"], r["other_metadata"])
        self.assertTrue(r["has_xmp"])
        self.assertIn("Example Author", r["xmp"].get("Creator", ""))
        self.assertFalse(r["encrypted"])

    def test_info_encrypted(self):
        src = make_pdf(self.p("enc.pdf"), [A4], meta={"/Title": "Secret"}, password=PASSWORD)
        with self.assertRaises(api.UserError):
            api.info(src)
        r = api.info(src, PASSWORD)
        self.assertTrue(r["encrypted"] and r["protected"])
        self.assertEqual(dict(r["metadata"])["Title"], "Secret")

    def test_rotated_page_size(self):
        src = self.p("rot.pdf")
        w = PdfWriter()
        w.add_blank_page(*A4).rotate(90)
        with open(src, "wb") as fh:
            w.write(fh)
        self.assertEqual(api.info(src)["sizes"][0]["size"], "297 × 210 mm (A4 landscape)")

    def test_clean(self):
        src = make_pdf(self.p("info.pdf"), [A4, LETTER], meta=self.META, xmp=True)
        before = self.snapshot(src)
        r = api.clean(src)
        self.assertEqual(r["path"], self.p("info.clean.pdf"))
        self.assertTrue(r["verified"] and r["had_xmp"])
        self.assertIn("Author", r["removed"])
        out = PdfReader(r["path"])
        self.assertFalse(out.metadata)
        self.assertIsNone(out.xmp_metadata)
        self.assertEqual(len(out.pages), 2)
        after = api.info(r["path"])
        self.assertEqual((after["metadata"], after["has_xmp"]), ([], False))
        self.assertEqual(self.snapshot(src), before)
        with open(r["path"], "rb") as fh:
            self.assertNotIn(b"Example Author", fh.read())

    def test_clean_encrypted(self):
        src = make_pdf(self.p("enc.pdf"), [A4], meta={"/Author": "Example Author"}, password=PASSWORD)
        r = api.clean(src, PASSWORD)
        self.assertTrue(r["verified"] and r["password_removed"])
        self.assertFalse(PdfReader(r["path"]).metadata)


class DispatchTests(Base):
    def test_errors_never_raise(self):
        a = api.Api()
        out = a.dispatch("nope", [])
        self.assertEqual((out["error"], out["code"]), ("unknown call 'nope'", "internal"))
        self.assertIn("error", a.dispatch("check_ranges", ["x", 3]))
        self.assertIn("error", a.dispatch("check_ranges", "not a list"))
        self.assertIn("error", a.dispatch("check_ranges", [1, 2, 3, 4, 5]))
        self.assertEqual(a.dispatch("check_ranges", ["2-3", 3])["result"]["count"], 2)

    def test_password_flag_reaches_the_page(self):
        locked = self.numbered("locked.pdf", 1, password=PASSWORD)
        out = api.Api().dispatch("inspect", [locked, ""])
        self.assertEqual(out["needs_password"], locked)
        self.assertEqual((out["code"], out["params"]), ("needs_password", {"name": "locked.pdf"}))
        out = api.Api().dispatch("inspect", [locked, "wrong"])
        self.assertEqual(out["code"], "wrong_password")
        self.assertTrue(out["wrong_password"])

    def test_error_codes_and_params(self):
        """The page translates errors by code; the values travel separately."""
        a = api.Api()
        cases = [
            (["6", 5], "ranges_past_end", {"page": 6, "count": 5}),
            (["5-3", 9], "ranges_backwards", {"item": "5-3", "fixed": "3-5"}),
            (["abc", 9], "ranges_bad_item", {"item": "abc"}),
            (["1,,2", 9], "ranges_empty_item", {}),
            (["0", 9], "ranges_from_one", {}),
            (["", 9], "ranges_empty", {}),
        ]
        for args, code, params in cases:
            with self.subTest(args=args):
                out = a.dispatch("check_ranges", args)
                self.assertEqual((out["code"], out["params"]), (code, params))
        src = self.numbered("تقرير.pdf", 3)
        out = a.dispatch("rotate_delete", [src, "", "", 90, "1-"])
        self.assertEqual(out["code"], "delete_all")
        out = a.dispatch("inspect", [self.p("missing.pdf")])
        self.assertEqual((out["code"], out["params"]["path"]), ("not_found", self.p("missing.pdf")))

    def test_every_raised_code_is_translated_in_the_page(self):
        import re
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "src", "leafpress", "api.py"), encoding="utf-8") as fh:
            codes = set(re.findall(r'UserError\(\s*"([a-z_]+)"', fh.read())) | {"internal", "http"}
        with open(os.path.join(here, "src", "leafpress", "ui", "index.html"), encoding="utf-8") as fh:
            page = fh.read()
        self.assertGreater(len(codes), 25)
        for code in sorted(codes):
            with self.subTest(code=code):
                self.assertEqual(page.count(f'"err.{code}"'), 2, f"err.{code} needs an English and an Arabic text")

    def test_page_sizes_are_structured(self):
        src = make_pdf(self.p("s.pdf"), [A4, (842, 595)])
        sizes = api.info(src)["sizes"]
        self.assertEqual([(s["w_mm"], s["h_mm"], s["paper"], s["orient"]) for s in sizes],
                         [(210, 297, "A4", "portrait"), (297, 210, "A4", "landscape")])


class FakeResponse:
    def __init__(self, body: bytes):
        self.body = body

    def read(self, n=-1):
        return self.body if n is None or n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class UpdateTests(unittest.TestCase):
    """No real network: urllib.request.urlopen is replaced in every test."""

    def run_check(self, body=None, error=None, version="0.2.0"):
        seen = {}

        def fake(req, timeout=None):
            seen["url"], seen["timeout"] = req.full_url, timeout
            seen["agent"] = req.get_header("User-agent")
            if error is not None:
                raise error
            return FakeResponse(body if isinstance(body, bytes) else json.dumps(body).encode())

        with mock.patch.object(api.urllib.request, "urlopen", fake), \
                mock.patch("leafpress.__version__", version):
            r = api.check_update()
        return r, seen

    def release(self, tag):
        return {"tag_name": tag, "html_url": f"https://github.com/RealAoss/leafpress/releases/tag/{tag}"}

    def test_newer(self):
        r, seen = self.run_check(self.release("v0.10.0"), version="0.9.1")
        self.assertEqual((r["status"], r["latest"], r["current"]), ("newer", "0.10.0", "0.9.1"))
        self.assertEqual(r["url"], "https://github.com/RealAoss/leafpress/releases/tag/v0.10.0")
        self.assertEqual(seen["url"], "https://api.github.com/repos/RealAoss/leafpress/releases/latest")
        self.assertEqual(seen["agent"], "leafpress/0.9.1")
        self.assertEqual(seen["timeout"], 10)

    def test_same_and_older(self):
        self.assertEqual(self.run_check(self.release("v0.2.0"))[0]["status"], "current")
        self.assertEqual(self.run_check(self.release("0.2"))[0]["status"], "current")
        self.assertEqual(self.run_check(self.release("v0.1.9"))[0]["status"], "current")

    def test_malformed_replies(self):
        for body in (b"not json", b"[]", b'{"tag_name": null}', b'{"tag_name": "latest"}', b"\xff\xfe"):
            with self.subTest(body=body):
                r, _ = self.run_check(body)
                self.assertEqual((r["status"], r["reason"]), ("error", "bad_reply"))

    def test_foreign_release_url_is_replaced(self):
        r, _ = self.run_check({"tag_name": "v9.0.0", "html_url": "https://example.com/evil"})
        self.assertEqual(r["url"], "https://github.com/RealAoss/leafpress/releases/latest")

    def test_network_problems(self):
        for err, reason in ((urllib.error.URLError("no network"), "offline"),
                            (TimeoutError("timed out"), "offline"),
                            (OSError("unreachable"), "offline"),
                            (urllib.error.HTTPError(api.RELEASES_API, 403, "rate limit", {}, None), "rate_limited"),
                            (urllib.error.HTTPError(api.RELEASES_API, 404, "not found", {}, None), "http")):
            with self.subTest(err=err):
                r, _ = self.run_check(error=err)
                self.assertEqual((r["status"], r["reason"]), ("error", reason))

    def test_dispatch_never_raises_and_ignores_page_timeout(self):
        with mock.patch.object(api.urllib.request, "urlopen", side_effect=urllib.error.URLError("x")) as m:
            out = api.Api().dispatch("check_update", [0.001])
        self.assertEqual(out["result"]["status"], "error")
        self.assertEqual(m.call_args.kwargs["timeout"], 10)

    def test_open_release_only_for_our_release_pages(self):
        with mock.patch.object(api.webbrowser, "open", return_value=True) as opened:
            self.assertTrue(api.open_release("https://github.com/RealAoss/leafpress/releases/tag/v0.3.0")["opened"])
            self.assertTrue(api.open_release("https://github.com/RealAoss/leafpress/releases/latest")["opened"])
            for bad in ("https://example.com/", "http://github.com/RealAoss/leafpress/releases/latest",
                        "https://github.com/RealAoss/other/releases/latest",
                        "https://github.com/RealAoss/leafpress/releases/../../evil",
                        "https://github.com.evil.example/RealAoss/leafpress/releases/x",
                        "https://github.com/RealAoss/leafpress/releases/x?y=1", "file:///C:/x", None, 5):
                with self.subTest(url=bad):
                    out = api.Api().dispatch("open_release", [bad])
                    self.assertEqual(out["code"], "bad_url")
            self.assertEqual(opened.call_count, 2)


class ServerTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.token = make_server(0, "test-token")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def post(self, body, token="test-token", host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api", data=json.dumps(body).encode(),
                                     headers={"X-Leafpress-Token": token, "Content-Type": "application/json"})
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code, None

    def test_page_carries_the_token(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=10) as res:
            self.assertIn(b'content="test-token"', res.read())

    def test_call(self):
        src = self.numbered("مستند.pdf", 4)
        status, out = self.post({"name": "inspect", "args": [src, ""]})
        self.assertEqual(status, 200)
        self.assertEqual(out["result"]["pages"], 4)
        status, out = self.post({"name": "extract", "args": [src, "", "2-3"]})
        self.assertEqual(widths(out["result"]["path"]), [20, 30])

    def test_wrong_token_or_host_is_refused(self):
        self.assertEqual(self.post({"name": "versions", "args": []}, token="guess")[0], 403)
        self.assertEqual(self.post({"name": "versions", "args": []}, host="evil.example:80")[0], 403)


if __name__ == "__main__":
    unittest.main()
