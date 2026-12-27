"""Tier 0 unit tests for vnpt_harness.container_pkg (_ooxml, _xml_extract, _http_client, gui_driver, audit)."""

from __future__ import annotations

import os
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import ModuleType

from vnpt_harness.container_pkg import load_bundle

PKG_DIR = Path(__file__).resolve().parent.parent / "vnpt_harness" / "container_pkg"


def _load_mod(name: str) -> ModuleType:
    if str(PKG_DIR) not in sys.path:
        sys.path.insert(0, str(PKG_DIR))
    spec = importlib.util.spec_from_file_location(name, PKG_DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestContainerPkg(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ooxml = _load_mod("_ooxml")
        cls.xml_ext = _load_mod("_xml_extract")
        cls.http_cli = _load_mod("_http_client")
        cls.gui_drv = _load_mod("gui_driver")
        cls.audit = _load_mod("audit")

    def test_load_bundle_contains_all_runtime_scripts(self) -> None:
        b = load_bundle()
        for expected in ("_utils.py", "_ooxml.py", "_xml_extract.py", "_http_client.py", "probe.py", "extract.py", "gui_driver.py", "audit.py"):
            self.assertIn(expected, b)
        self.assertNotIn("__init__.py", b)

    def test_gui_driver_scroll_sign_wait_and_right_click_bounds(self) -> None:
        down = self.gui_drv._normalize_http_op({"type": "scroll_down", "amount": 4})
        self.assertEqual(down["dy"], 4)
        up = self.gui_drv._normalize_http_op({"type": "scroll_up", "amount": 4})
        self.assertEqual(up["dy"], -4)
        w = self.gui_drv._normalize_http_op({"type": "wait", "seconds": 0.0})
        self.assertGreater(w["seconds"], 0.0)
        with self.assertRaises(ValueError):
            self.gui_drv._normalize_http_op({"type": "right_click", "x": 100, "y": 700})

    def test_cookie_normalization_prevents_double_session_prefix(self) -> None:
        self.assertEqual(self.http_cli.normalize_session_cookie("session=abc123"), "session=abc123")
        self.assertEqual(self.http_cli.normalize_session_cookie("Cookie: session=abc123"), "session=abc123")
        self.assertEqual(self.http_cli.normalize_session_cookie("abc123"), "session=abc123")

    def test_xml_extract_parses_vietnamese_einvoice(self) -> None:
        sample = """<?xml version="1.0" encoding="UTF-8"?>
        <HDon><DLHDon>
          <TTChung><SHDon>000123</SHDon><KHHDon>C26TAA</KHHDon><NLap>2026-09-10</NLap><DVTTe>VND</DVTTe></TTChung>
          <NDHDon>
            <NBan><Ten>Cong ty A</Ten><MST>0101234567</MST></NBan>
            <NMua><Ten>Cong ty B</Ten><MST>0307654321</MST></NMua>
            <DSHHDVu><HHDVu><THHDVu>Dich vu</THHDVu><SLuong>2</SLuong><DGia>100000</DGia><ThTien>200000</ThTien></HHDVu></DSHHDVu>
            <TToan><TgTCThue>200000</TgTCThue><TgTThue>20000</TgTThue><TgTTTBSo>220000</TgTTTBSo></TToan>
          </NDHDon>
        </DLHDon></HDon>"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "HD_001.xml"
            p.write_text(sample, encoding="utf-8")
            out = self.xml_ext.extract_xml(p)
            self.assertTrue(out["ok"])
            self.assertEqual(out["header"]["SHDon"], "000123")
            self.assertEqual(out["seller"]["MST"], "0101234567")

    def test_docx_preserves_strikethrough(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.docx"
            doc_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p>'
                '<w:r><w:t>Active </w:t></w:r>'
                '<w:r><w:rPr><w:strike/></w:rPr><w:t>Cancelled</w:t></w:r>'
                '</w:p></w:body></w:document>'
            )
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("word/document.xml", doc_xml)
            txt = self.ooxml.dump_docx(p)
            self.assertIn("Active", txt)
            self.assertIn("[STRIKETHROUGH: Cancelled]", txt)

    def test_extract_cli_contracts(self) -> None:
        """Verify extract.py accepts the EXACT CLI flags used by agent, vision_batch, post_audit, solver_compiler, and verifier_gate."""
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        ext_mod = _load_mod("extract")
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "a.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
            staged = Path(td) / "staged"
            staged.mkdir()
            (staged / "answer.json").write_text('{"q1": 42}', encoding="utf-8")
            hashes = Path(td) / "hashes.json"
            hashes.write_text("{}", encoding="utf-8")

            cli_calls = [
                (["extract.py", "image", str(img)], "b64"),
                (["extract.py", "pdf-pages", str(img), "--dpi", "150", "--pages", "1-2"], "ok"),
                (["extract.py", "fetch-pages", "--urls-json", "[]"], "pages"),
                (["extract.py", "staged-inspect", "--dir", str(staged)], "preview"),
                (["extract.py", "introspect-schemas", str(staged / "answer.json")], "schemas"),
                (["extract.py", "fast-e3-stat", "--hashes", str(hashes)], "input_intact_ok"),
            ]
            for argv, expected_key in cli_calls:
                buf = io.StringIO()
                with patch.object(sys, "argv", argv), redirect_stdout(buf):
                    ext_mod.main()
                raw = buf.getvalue().strip()
                self.assertIn(expected_key, raw, msg=f"CLI failed for {argv}: {raw[:200]}")

    def test_audit_promote_staged_recursive_and_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            staged = Path(td) / "staged"
            out = Path(td) / "output"
            (staged / "config").mkdir(parents=True)
            (staged / "config" / "app.ini").write_text("[a]\nk=1\n", encoding="utf-8")
            (staged / "config" / "run.service").write_text("[Unit]\n", encoding="utf-8")
            (staged / "ho_so_du_thau").mkdir(parents=True)
            (staged / "ho_so_du_thau" / "doc.pdf").write_bytes(b"%PDF-1.4")
            (staged / "action_plan.json").write_text("{}", encoding="utf-8")
            # Run promote-staged via captured stdout.
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.audit.cmd_promote_staged(["--staged-dir", str(staged), "--output-dir", str(out)])
            data = json.loads(buf.getvalue().strip())
            self.assertTrue(data["ok"])
            self.assertTrue((out / "config" / "app.ini").is_file())
            self.assertTrue((out / "config" / "run.service").is_file())
            self.assertTrue((out / "ho_so_du_thau" / "doc.pdf").is_file())
            self.assertFalse((out / "action_plan.json").exists())

    def test_probe_portal_map_selection_parsing_bounding_and_redaction(self) -> None:
        from unittest.mock import patch

        probe_mod = _load_mod("probe")

        # 1. Target selection: distinct .local instruction URLs (no gui.local) + uncovered host roots, capped at 4.
        targets = probe_mod._select_biz_http_targets(
            hosts=["gui.local", "shop.local", "mail.local", "erp.local", "extra.local", "other.local"],
            instruction_urls=[
                "http://gui.local:8000/",
                "http://shop.local:8080/orders?month=9",
                "http://shop.local:8080/orders?month=9",  # duplicate
                "https://example.com/ignored",
                "http://mail.local:8080/inbox",
            ],
        )
        self.assertEqual(len(targets), 4)
        self.assertEqual(targets[0], "http://shop.local:8080/orders?month=9")
        self.assertEqual(targets[1], "http://mail.local:8080/inbox")
        self.assertEqual(targets[2], "http://erp.local:8080/")
        self.assertEqual(targets[3], "http://extra.local:8080/")

        # 2. Entry parsing, caps, and secret/cookie/Bearer/hidden-value redaction.
        secret_val = "s3cr3tSessToken987654"
        links_html = "".join(f'<a href="/item/{i}">Link {i}</a>' for i in range(35))
        forms_html = "".join(
            f'<form method="POST" action="/act/{i}">'
            f'<input type="hidden" name="csrf" value="TOP_SECRET_CSRF_{i}">'
            f'<input type="text" name="note" value="SECRET_VAL_{i}">'
            f'</form>'
            for i in range(14)
        )
        scripts_html = "<script>" + "".join(f'fetch("/api/v1/endpoint_{i}");' for i in range(20)) + "</script>"
        long_text = (
            f"Welcome Cookie: session={secret_val} Authorization: Bearer abcdef1234567890XYZ "
            + ("Revenue report detail line. " * 60)
        )
        html = f"<html><head><title>Portal Home</title></head><body>{links_html}{forms_html}{scripts_html}<p>{long_text}</p></body></html>"

        secrets = probe_mod._extract_cookie_secrets(f"session={secret_val}")
        entry = probe_mod._build_portal_map_entry(
            "http://shop.local:8080/",
            {"status": 200, "ok": True, "final_url": "http://shop.local:8080/dashboard", "body": html},
            secrets=secrets,
        )
        self.assertEqual(entry["url"], "http://shop.local:8080/")
        self.assertEqual(entry["final_url"], "http://shop.local:8080/dashboard")
        self.assertEqual(entry["status"], 200)
        self.assertTrue(entry["ok"])
        self.assertEqual(entry["title"], "Portal Home")
        self.assertLessEqual(len(entry["links"]), 25)
        self.assertTrue(all("href" in ln and "text" in ln for ln in entry["links"]))
        self.assertLessEqual(len(entry["forms"]), 10)
        self.assertTrue(all({"action", "method", "inputs"} <= set(fm.keys()) for fm in entry["forms"]))
        self.assertLessEqual(len(entry["api_endpoints"]), 15)
        self.assertLessEqual(len(entry["text_preview"]), 700)

        dumped = json.dumps(entry, ensure_ascii=False)
        self.assertNotIn(secret_val, dumped)
        self.assertNotIn("abcdef1234567890XYZ", dumped)
        self.assertNotIn("TOP_SECRET_CSRF_", dumped)
        self.assertNotIn("SECRET_VAL_", dumped)

        # 3. Manifest bounding guarantees <= 3,500 chars serialized across 4 rich entries.
        four_entries = [dict(entry, url=f"http://svc{i}.local:8080/") for i in range(4)]
        bounded = probe_mod._bound_portal_map(four_entries, max_chars=3500)
        self.assertLessEqual(len(json.dumps(bounded, ensure_ascii=False)), 3500)
        self.assertEqual(len(bounded), 4)

        # 4. _probe_biz_http_readiness passes normalized cookie and returns (readiness, portal_map) with zero leaks.
        with tempfile.TemporaryDirectory() as td:
            sess_file = Path(td) / ".session"
            sess_file.write_text(f"Cookie: session={secret_val}\n", encoding="utf-8")
            seen_sessions: list[str | None] = []
            seen_timeouts: list[float] = []

            def _fake_http_get(url, *, session=None, timeout=5.0, follow_redirects=True, **kw):
                seen_sessions.append(session)
                seen_timeouts.append(timeout)
                return {
                    "status": 200,
                    "ok": True,
                    "final_url": url,
                    "is_login_redirect": False,
                    "body": html,
                }

            with patch.object(probe_mod, "http_get", side_effect=_fake_http_get):
                readiness, pmap, *_ = probe_mod._probe_biz_http_readiness(
                    hosts=["shop.local"],
                    instruction_urls=["http://shop.local:8080/orders"],
                    session_path=sess_file,
                    timeout_sec=10.0,
                    extracted_dir=Path(td) / "extracted",
                    deep_discover=False,
                )
            self.assertTrue(readiness["ok"])
            self.assertTrue(readiness["has_session_cookie"])
            self.assertEqual(seen_sessions, [f"session={secret_val}"])
            self.assertTrue(all(t <= 6.0 for t in seen_timeouts))
            self.assertEqual(len(pmap), 1)
            self.assertNotIn(secret_val, json.dumps({"readiness": readiness, "portal_map": pmap}))

    def test_probe_v52_markdown_url_backtick_stripping_and_saved_html(self) -> None:
        from unittest.mock import patch

        probe_mod = _load_mod("probe")

        # 1. Markdown URLs wrapped in backticks / emphasis / angle brackets are stripped cleanly.
        instr = (
            "Read `http://mail.local:8080/mail` now, then check **http://shop.local:8080/orders**, "
            "and <http://erp.local:8080/invoices>."
        )
        with patch.object(probe_mod, "_resolve_host", return_value=[]):
            _, _, urls = probe_mod.discover_hosts_and_urls(instr)
        self.assertEqual(
            urls,
            [
                "http://mail.local:8080/mail",
                "http://shop.local:8080/orders",
                "http://erp.local:8080/invoices",
            ],
        )
        self.assertTrue(all("`" not in u and "*" not in u and ">" not in u for u in urls))

        # _select_biz_http_targets also defends against raw backtick-suffixed URLs.
        targets = probe_mod._select_biz_http_targets(
            hosts=["mail.local"],
            instruction_urls=["http://mail.local:8080/mail`"],
        )
        self.assertEqual(targets, ["http://mail.local:8080/mail"])

        # 2. _probe_biz_http_readiness saves sanitized landing HTML to extracted/portal_<idx>.html and sets saved_html.
        secret_val = "v52SecretSession999888"
        raw_html = (
            "<html><head><title>Inbox</title></head>"
            f"<body><p>Cookie: session={secret_val}</p>"
            "<p>Authorization: Bearer secretTokenXYZ123456</p>"
            "<table id='msgs'><tr><td>Msg 1</td></tr></table></body></html>"
        )
        with tempfile.TemporaryDirectory() as td:
            sess_file = Path(td) / ".session"
            sess_file.write_text(f"session={secret_val}\n", encoding="utf-8")
            ext_dir = Path(td) / "extracted"

            def _fake_http_get(url, *, session=None, timeout=5.0, follow_redirects=True, **kw):
                if "mail.local" in url:
                    return {
                        "status": 200,
                        "ok": True,
                        "final_url": url,
                        "is_login_redirect": False,
                        "body": raw_html,
                    }
                return {
                    "status": 404,
                    "ok": False,
                    "final_url": url,
                    "is_login_redirect": False,
                    "body": "<html><body>Not Found</body></html>",
                }

            with patch.object(probe_mod, "http_get", side_effect=_fake_http_get):
                readiness, pmap, *_ = probe_mod._probe_biz_http_readiness(
                    hosts=["mail.local", "shop.local"],
                    instruction_urls=["http://mail.local:8080/mail", "http://shop.local:8080/missing"],
                    session_path=sess_file,
                    extracted_dir=ext_dir,
                )
            self.assertFalse(readiness["ok"])
            self.assertEqual(len(pmap), 2)

            expected_saved = ext_dir / "portal_0.html"
            self.assertEqual(pmap[0].get("saved_html"), str(expected_saved))
            self.assertTrue(expected_saved.is_file())
            saved_text = expected_saved.read_text(encoding="utf-8")
            # HTML structure preserved while secrets/headers redacted.
            self.assertIn("<table id='msgs'><tr><td>Msg 1</td></tr></table>", saved_text)
            self.assertIn("</body></html>", saved_text)
            self.assertNotIn(secret_val, saved_text)
            self.assertNotIn("secretTokenXYZ123456", saved_text)

            # Non-OK response must NOT save portal_1.html or set saved_html.
            self.assertNotIn("saved_html", pmap[1])
            self.assertFalse((ext_dir / "portal_1.html").exists())

            # _bound_portal_map preserves saved_html.
            bounded = probe_mod._bound_portal_map(pmap, max_chars=3500)
            self.assertEqual(bounded[0].get("saved_html"), str(expected_saved))

    def test_v53_fetch_file_valid_binary_vs_html_and_magic_rejection(self) -> None:
        import io
        import threading
        from contextlib import redirect_stdout
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import patch

        ext_mod = _load_mod("extract")
        seen_cookies: list[str] = []
        valid_pdf = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"
        login_html = (
            "<html><head><title>Đăng nhập hệ thống</title></head>"
            "<body><p>Vui lòng đăng nhập để tiếp tục.</p>"
            "<form action='/login' method='POST'><input type='password' name='pw'></form></body></html>"
        ).encode("utf-8")

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                seen_cookies.append(self.headers.get("Cookie", ""))
                if self.path == "/files/good.pdf":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.end_headers()
                    self.wfile.write(valid_pdf)
                elif self.path == "/files/login_gate.pdf":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(login_html)
                elif self.path == "/files/bad_magic.pdf":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.end_headers()
                    self.wfile.write(b"NOT_A_REAL_PDF_PAYLOAD_12345")
                elif self.path == "/ok_page":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"<html><head><title>Orders</title></head><body><p>Order #1</p></body></html>")
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                cookie_file = Path(td) / ".session"
                cookie_file.write_text("Cookie: session=session=tok123\n", encoding="utf-8")

                # 1. Valid PDF download via fetch-file CLI succeeds and writes exact bytes.
                out_good = Path(td) / "good.pdf"
                buf = io.StringIO()
                argv_good = [
                    "extract.py", "fetch-file", f"http://127.0.0.1:{port}/files/good.pdf",
                    "--out", str(out_good), "--cookie-file", str(cookie_file),
                ]
                with patch.object(sys, "argv", argv_good), redirect_stdout(buf):
                    ext_mod.main()
                res_good = json.loads(buf.getvalue().strip())
                self.assertTrue(res_good["ok"])
                self.assertEqual(res_good["bytes"], len(valid_pdf))
                self.assertEqual(out_good.read_bytes(), valid_pdf)
                self.assertEqual(seen_cookies[-1], "session=tok123")

                # 2. HTML login page returned for .pdf URL is rejected without writing file, CLI exits 1.
                out_html = Path(td) / "login_gate.pdf"
                buf2 = io.StringIO()
                argv_html = [
                    "extract.py", "fetch-file", f"http://127.0.0.1:{port}/files/login_gate.pdf",
                    "--out", str(out_html), "--cookie-file", str(cookie_file),
                ]
                with patch.object(sys, "argv", argv_html), redirect_stdout(buf2):
                    with self.assertRaises(SystemExit) as cm:
                        ext_mod.main()
                self.assertEqual(cm.exception.code, 1)
                res_html = json.loads(buf2.getvalue().strip())
                self.assertFalse(res_html["ok"])
                self.assertIn("AUTH_OR_HTML_RESPONSE", res_html["error"])
                self.assertFalse(out_html.exists())

                # 3. Magic-byte mismatch for .pdf is rejected without writing file.
                out_bad = Path(td) / "bad_magic.pdf"
                res_bad = self.http_cli.fetch_file(
                    f"http://127.0.0.1:{port}/files/bad_magic.pdf",
                    out_bad,
                    cookie_file=cookie_file,
                )
                self.assertFalse(res_bad["ok"])
                self.assertIn("MAGIC_MISMATCH", res_bad["error"])
                self.assertFalse(out_bad.exists())

                # 4. http_get detects HTTP 200 login-page body without false positive on normal page.
                g_login = self.http_cli.http_get(f"http://127.0.0.1:{port}/files/login_gate.pdf")
                self.assertFalse(g_login["ok"])
                self.assertTrue(g_login["is_login_redirect"])
                self.assertTrue(g_login["is_login_page"])

                g_ok = self.http_cli.http_get(f"http://127.0.0.1:{port}/ok_page")
                self.assertTrue(g_ok["ok"])
                self.assertFalse(g_ok["is_login_page"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_v53_html_fetch_multi_url_and_introspect_schemas_upgraded(self) -> None:
        import io
        import threading
        from contextlib import redirect_stdout
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import patch

        ext_mod = _load_mod("extract")
        page1_html = (
            "<html><head><title>Page One</title><style>.x{color:red}</style></head>"
            "<body><script>var secret='noise';</script>"
            "<table><thead><tr><th>Code</th><th>Amount</th></tr></thead>"
            "<tbody><tr><td>A01</td><td>1500</td></tr></tbody></table>"
            "<a href='/files/doc1.pdf'>Spec PDF</a>"
            "<form method='POST' action='/submit'><input name='id' type='text'></form>"
            "</body></html>"
        ).encode("utf-8")
        page2_html = (
            "<html><head><title>Page Two</title></head>"
            "<body><p>Second page content</p></body></html>"
        ).encode("utf-8")

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page1_html if self.path == "/p1" else page2_html)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                # 1. Multi-URL html-fetch (2 positional URLs) succeeds concurrently without EXIT=2.
                out_dir = Path(td) / "fetched"
                buf = io.StringIO()
                argv_multi = [
                    "extract.py", "html-fetch",
                    f"http://127.0.0.1:{port}/p1",
                    f"http://127.0.0.1:{port}/p2",
                    "--out-dir", str(out_dir),
                ]
                with patch.object(sys, "argv", argv_multi), redirect_stdout(buf):
                    ext_mod.main()
                res_multi = json.loads(buf.getvalue().strip())
                self.assertTrue(res_multi["ok"])
                self.assertEqual(res_multi["count"], 2)
                self.assertEqual(res_multi["ok_count"], 2)
                p0 = json.loads((out_dir / "page_0000.json").read_text(encoding="utf-8"))
                self.assertEqual(p0["title"], "Page One")
                self.assertEqual(p0["tables"][0]["headers"], ["Code", "Amount"])
                self.assertEqual(p0["tables"][0]["rows_dict"][0]["Code"], "A01")
                self.assertNotIn("secret='noise'", p0["text"])
                self.assertEqual(len(p0["attachments"]), 1)

                # 2. Upgraded introspect-schemas covers nested .json, .html tables, and .txt preview.
                nested_json = Path(td) / "nested.json"
                nested_json.write_text(
                    json.dumps({
                        "meta": {"version": 2, "source": "portal"},
                        "records": [
                            {"id": i, "tags": ["a", "b"], "note": "x" * 200}
                            for i in range(10)
                        ],
                    }),
                    encoding="utf-8",
                )
                sample_html = Path(td) / "sample.html"
                sample_html.write_bytes(page1_html)
                sample_txt = Path(td) / "notes.txt"
                sample_txt.write_text("\n".join(f"Line {i:03d}: " + ("abc " * 10) for i in range(60)), encoding="utf-8")

                buf_sc = io.StringIO()
                argv_sc = ["extract.py", "introspect-schemas", str(nested_json), str(sample_html), str(sample_txt)]
                with patch.object(sys, "argv", argv_sc), redirect_stdout(buf_sc):
                    ext_mod.main()
                sc_out = json.loads(buf_sc.getvalue().strip())
                self.assertTrue(sc_out["ok"])
                by_type = {s["type"]: s for s in sc_out["schemas"]}
                self.assertIn("json_object", by_type)
                self.assertIn("structure", by_type["json_object"])
                self.assertIn("records", by_type["json_object"]["structure"])
                self.assertIn("sample", by_type["json_object"])
                self.assertLessEqual(len(json.dumps(by_type["json_object"]["sample"])), 1500)

                self.assertIn("html", by_type)
                self.assertEqual(by_type["html"]["table_count"], 1)
                self.assertEqual(by_type["html"]["tables"][0]["headers"], ["Code", "Amount"])
                self.assertEqual(by_type["html"]["tables"][0]["row_count"], 1)
                self.assertEqual(by_type["html"]["attachment_count"], 1)
                self.assertNotIn("secret='noise'", by_type["html"]["text_snippet"])

                self.assertIn("text", by_type)
                self.assertEqual(by_type["text"]["line_count"], 60)
                self.assertTrue(by_type["text"]["truncated"])
                self.assertIn("TRUNCATED", by_type["text"]["preview"])
                self.assertIn("Line 000:", by_type["text"]["preview"])
                self.assertIn("Line 059:", by_type["text"]["preview"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_v53_probe_saves_portal_json_redacts_form_values_and_exposes_attachments(self) -> None:
        from unittest.mock import patch

        probe_mod = _load_mod("probe")
        raw_html = (
            "<html><head><title>Portal</title></head><body>"
            "<a href='/files/guide.pdf'>Download Guide</a>"
            "<form method='POST' action='/save'>"
            "<input type='hidden' name='csrf' value='SECRET_CSRF_TOKEN_999'>"
            "<input type='text' name='note' value='PRIVATE_NOTE'>"
            "</form></body></html>"
        )
        with tempfile.TemporaryDirectory() as td:
            ext_dir = Path(td) / "extracted"

            def _fake_get(url, **kw):
                return {"status": 200, "ok": True, "final_url": url, "is_login_redirect": False, "body": raw_html}

            with patch.object(probe_mod, "http_get", side_effect=_fake_get):
                _, pmap, *_ = probe_mod._probe_biz_http_readiness(
                    hosts=["erp.local"],
                    instruction_urls=["http://erp.local:8080/"],
                    extracted_dir=ext_dir,
                )
            self.assertEqual(len(pmap), 1)
            saved_json_p = Path(pmap[0]["saved_json"])
            self.assertTrue(saved_json_p.is_file())
            txt = saved_json_p.read_text(encoding="utf-8")
            self.assertNotIn("SECRET_CSRF_TOKEN_999", txt)
            self.assertNotIn("PRIVATE_NOTE", txt)
            self.assertEqual(len(pmap[0]["attachments"]), 1)
            self.assertEqual(pmap[0]["attachments"][0]["url"], "http://erp.local:8080/files/guide.pdf")

    def test_v531_patch_xlsx_nested_sheet_dict_and_strict_cell_ref_validation(self) -> None:
        def _make_minimal_xlsx(path: Path) -> None:
            content_types = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                '</Types>'
            )
            root_rels = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                '</Relationships>'
            )
            workbook_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>'
                '</workbook>'
            )
            wb_rels = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                '</Relationships>'
            )
            sheet1_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Header</t></is></c></row></sheetData>'
                '</worksheet>'
            )
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("[Content_Types].xml", content_types)
                zf.writestr("_rels/.rels", root_rels)
                zf.writestr("xl/workbook.xml", workbook_xml)
                zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
                zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml)

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.xlsx"
            _make_minimal_xlsx(src)

            # 1. Nested {"Sheet1": {"D5": ..., "E5": ...}} expands cleanly and passes audit_xlsx.
            dst_ok = Path(td) / "ok.xlsx"
            res_ok = self.ooxml.patch_xlsx(src, dst_ok, {"Sheet1": {"D5": "Group 1", "E5": 42}})
            self.assertTrue(res_ok["ok"], msg=res_ok)
            self.assertEqual(sorted(res_ok["updated_cells"]), ["Sheet1!D5", "Sheet1!E5"])
            aud = self.ooxml.audit_xlsx(dst_ok, require_cached_values=False, recalc_check=False)
            self.assertTrue(aud["ok"], msg=aud)
            dumped = self.ooxml.dump_xlsx(dst_ok, max_rows=20)
            cells_map = {
                cref: val
                for row in dumped["sheets"]["Sheet1"]
                for cref, val in (row.get("cells") or {}).items()
            }
            cols_by_row = {row["row"]: row.get("cols") or {} for row in dumped["sheets"]["Sheet1"]}
            self.assertEqual(cells_map.get("D5"), "Group 1")
            self.assertEqual(str(cells_map.get("E5")), "42")
            self.assertEqual(cols_by_row[5].get("D"), "Group 1")
            self.assertEqual(str(cols_by_row[5].get("E")), "42")

            # 2. Invalid cell ref (SHEET1) is rejected BEFORE touching/creating dst.
            dst_bad_ref = Path(td) / "bad_ref.xlsx"
            res_bad_ref = self.ooxml.patch_xlsx(src, dst_bad_ref, {"Sheet1!SHEET1": "corrupt"})
            self.assertFalse(res_bad_ref["ok"])
            self.assertIn("Invalid Excel cell reference", res_bad_ref["error"])
            self.assertFalse(dst_bad_ref.exists())

            # 3. Dict or list cell value is rejected BEFORE touching/creating dst.
            dst_bad_val = Path(td) / "bad_val.xlsx"
            for bad_edit in (
                {"Sheet1!D5": {"nested": "oops"}},
                {"Sheet1!D5": ["a", "b"]},
                {"UnknownSheet": {"D5": "x"}},
            ):
                res_bv = self.ooxml.patch_xlsx(src, dst_bad_val, bad_edit)
                self.assertFalse(res_bv["ok"], msg=f"Expected failure for {bad_edit}")
                self.assertFalse(dst_bad_val.exists())

    def test_v531_fetch_pages_parse_html_flattens_top_level_and_omits_raw_body(self) -> None:
        import io
        import threading
        from contextlib import redirect_stdout
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import patch

        ext_mod = _load_mod("extract")
        page_html = (
            "<html><head><title>Orders List</title></head>"
            "<body><script>var hidden='raw_js';</script>"
            "<table><thead><tr><th>Order</th><th>Total</th></tr></thead>"
            "<tbody><tr><td>ORD-1</td><td>500</td></tr></tbody></table>"
            "<a href='/detail/1'>Detail</a>"
            "<a href='/files/inv.pdf'>Invoice PDF</a>"
            "</body></html>"
        ).encode("utf-8")

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page_html)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{port}/orders"
            with tempfile.TemporaryDirectory() as td:
                # 1. --out-dir mode writes flattened page_0000.json with zero raw body.
                out_dir = Path(td) / "pages"
                buf = io.StringIO()
                argv_od = [
                    "extract.py", "fetch-pages",
                    "--urls-json", json.dumps([url]),
                    "--parse-html", "--out-dir", str(out_dir),
                ]
                with patch.object(sys, "argv", argv_od), redirect_stdout(buf):
                    ext_mod.main()
                summary = json.loads(buf.getvalue().strip())
                self.assertTrue(summary["ok"])
                self.assertEqual(summary["pages"][0]["table_count"], 1)
                saved = json.loads((out_dir / "page_0000.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["title"], "Orders List")
                self.assertEqual(saved["tables"][0]["headers"], ["Order", "Total"])
                self.assertEqual(len(saved["attachments"]), 1)
                self.assertEqual(len(saved["links"]), 2)
                self.assertNotIn("body", saved)
                self.assertNotIn("parsed", saved)

                # 2. stdout mode (no --out-dir) also hoists top-level keys and omits body.
                buf2 = io.StringIO()
                argv_std = ["extract.py", "fetch-pages", "--urls-json", json.dumps([url]), "--parse-html"]
                with patch.object(sys, "argv", argv_std), redirect_stdout(buf2):
                    ext_mod.main()
                stdout_data = json.loads(buf2.getvalue().strip())
                self.assertTrue(stdout_data["ok"])
                p0 = stdout_data["pages"][0]
                self.assertEqual(p0["tables"][0]["rows_dict"][0]["Order"], "ORD-1")
                self.assertNotIn("body", p0)
                self.assertNotIn("parsed", p0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_v540_introspect_schemas_deep_xlsx_json_and_pdf_text(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        ext_mod = _load_mod("extract")
        xlsx_json_data = {
            "sheets": {
                "Sheet1": [
                    {
                        "row": 2,
                        "cells": {"A2": "UV-01", "B2": "Alice Nguyen", "C2": "alice@example.local"},
                        "cols": {"A": "UV-01", "B": "Alice Nguyen", "C": "alice@example.local"},
                    },
                    {
                        "row": 3,
                        "cells": {"A3": "UV-02", "B3": "Bob Tran", "C3": "bob@example.local"},
                        "cols": {"A": "UV-02", "B": "Bob Tran", "C": "bob@example.local"},
                    },
                ]
            },
            "sheet_stats": {"Sheet1": {"total_rows": 2}},
        }
        with tempfile.TemporaryDirectory() as td:
            xj = Path(td) / "schedule.xlsx.json"
            xj.write_text(json.dumps(xlsx_json_data, ensure_ascii=False), encoding="utf-8")
            pdf_p = Path(td) / "notice.pdf"
            pdf_p.write_bytes(b"%PDF-1.4\n%%EOF\n")

            buf = io.StringIO()
            argv = ["extract.py", "introspect-schemas", str(xj), str(pdf_p)]
            with (
                patch.object(sys, "argv", argv),
                patch.object(ext_mod.shutil, "which", return_value="/usr/bin/pdftotext"),
                patch.object(ext_mod.subprocess, "check_output", return_value="Urgent notice: slot blocked on 2026-10-15\n"),
                redirect_stdout(buf),
            ):
                ext_mod.main()
            out = json.loads(buf.getvalue().strip())
            self.assertTrue(out["ok"])
            by_type = {s["type"]: s for s in out["schemas"]}
            self.assertIn("json_object", by_type)
            sample_ser = json.dumps(by_type["json_object"]["sample"], ensure_ascii=False)
            self.assertNotIn("<dict keys=", sample_ser)
            self.assertIn("UV-01", sample_ser)
            self.assertIn("alice@example.local", sample_ser)

            self.assertIn("pdf_text", by_type)
            self.assertGreater(by_type["pdf_text"]["char_count"], 0)
            self.assertIn("Urgent notice: slot blocked", by_type["pdf_text"]["text_preview"])

    def test_v540_structured_html_and_fetch_pages_row_links_and_truncated_hint(self) -> None:
        import io
        import threading
        from contextlib import redirect_stdout
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import patch

        ext_mod = _load_mod("extract")
        table_html = (
            "<html><head><title>Tickets</title></head><body>"
            "<table><thead><tr><th>ID</th><th>Content</th></tr></thead>"
            "<tbody>"
            "<tr><td><a href='/admin/tickets/T-101'>T-101</a></td><td>Phone 0948 575 …</td></tr>"
            "<tr><td><a href='/admin/tickets/T-102'>T-102</a></td><td>Address 123 Main...</td></tr>"
            "</tbody></table></body></html>"
        )
        parsed = self.http_cli.parse_html_structured(table_html, base_url="http://shop.local:8080/admin/tickets")
        tb = parsed["tables"][0]
        self.assertTrue(tb["has_truncated_cells"])
        flat_links = [u for row_ls in tb["row_links"] for u in row_ls]
        self.assertIn("http://shop.local:8080/admin/tickets/T-101", flat_links)
        self.assertIn("http://shop.local:8080/admin/tickets/T-102", flat_links)

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(table_html.encode("utf-8"))

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{port}/admin/tickets"
            with tempfile.TemporaryDirectory() as td:
                out_dir = Path(td) / "pages"
                buf = io.StringIO()
                argv = [
                    "extract.py", "fetch-pages",
                    "--urls-json", json.dumps([url]),
                    "--parse-html", "--out-dir", str(out_dir),
                ]
                with patch.object(sys, "argv", argv), redirect_stdout(buf):
                    ext_mod.main()
                summary = json.loads(buf.getvalue().strip())
                p0_sum = summary["pages"][0]
                self.assertTrue(p0_sum["has_truncated_cells"])
                self.assertIn(f"http://127.0.0.1:{port}/admin/tickets/T-101", p0_sum["row_links"])
                self.assertIn("TRUNCATED_TABLE_CELLS", p0_sum["hint"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
