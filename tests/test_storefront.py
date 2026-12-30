"""Pruebas locales: sin credenciales, servicios externos ni pedidos reales."""
import os
import tempfile
from pathlib import Path
import unittest
from html.parser import HTMLParser
from unittest.mock import patch

# Importar la app inicializa la base; usa exclusivamente una SQLite en memoria
# y evita leer .env en este proceso de prueba.
with patch.dict(os.environ, {"DATABASE_URL": "sqlite:///:memory:", "PAYMENTS_ENABLED": "false"}):
    with patch("dotenv.load_dotenv", return_value=False):
        import app as storefront


class PageElements(HTMLParser):
    """Inspecciona los controles reales, sin confundirlos con texto de scripts."""
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


class StorefrontTests(unittest.TestCase):
    def setUp(self):
        self.client = storefront.app.test_client()
        storefront.app.config.update(TESTING=True, PAYMENTS_ENABLED=False)

    def test_checkout_is_closed_even_with_configured_gateways(self):
        with patch.object(storefront.payments_stripe, "is_configured", return_value=True), \
             patch.object(storefront.orders, "create_order") as create_order, \
             patch.object(storefront, "_start_stripe") as stripe:
            for gateway in ("stripe", "mercadopago"):
                response = self.client.post("/api/checkout", json={
                    "cart": [{"id": "zeuzdnc-touch", "qty": 1}],
                    "customer": {"name": "Prueba", "email": "test@example.com"},
                    "gateway": gateway,
                })
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json["code"], "payments_not_enabled")
            create_order.assert_not_called()
            stripe.assert_not_called()

    def test_disabled_store_context_has_no_payment_options(self):
        with storefront.app.test_request_context("/?region=MX"), \
             patch.object(storefront.payments_stripe, "is_configured", return_value=True):
            storefront.resolve_region()
            context = storefront.inject_globals()
            self.assertFalse(context["payments_enabled"])
            self.assertFalse(context["store"]["payments_enabled"])
            self.assertEqual(context["store"]["gateways"], [])

    def test_disabled_checkout_shows_summary_without_collecting_customer_data(self):
        for region in ("MX", "US"):
            with self.subTest(region=region):
                response = self.client.get("/checkout?region=" + region)
                self.assertEqual(response.status_code, 200)
                elements = PageElements(response.text).elements
                self.assertFalse(any(tag in {"form", "input", "textarea", "select"}
                                     for tag, attrs in elements))
                self.assertFalse(any(attrs.get("id") == "submit-btn"
                                     for tag, attrs in elements))
                self.assertTrue(any(attrs.get("id") == "checkout-items"
                                    for tag, attrs in elements))
                self.assertTrue(any(attrs.get("id") == "checkout-total"
                                    for tag, attrs in elements))
                self.assertIn("No se ha realizado ningún pedido ni cargo.", response.text)

    def test_home_presents_all_three_active_products(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        product_ids = [attrs["data-product-id"]
                       for tag, attrs in PageElements(response.text).elements
                       if tag == "article" and "data-product-id" in attrs]
        self.assertCountEqual(product_ids, ["zeuzdnc-touch", "zeuzdnc-headless", "izeuz-ios"])

    def test_download_page_links_to_both_downloads_and_their_checksums(self):
        response = self.client.get("/descargas")
        self.assertEqual(response.status_code, 200)
        links = {attrs.get("href") for tag, attrs in PageElements(response.text).elements if tag == "a"}
        for item in storefront.DOWNLOADS:
            self.assertIn("/descargas/" + item["id"], links)
            self.assertIn("/descargas/" + item["id"] + "/sha256", links)

    def test_product_pages_cart_and_legacy_links_render(self):
        for path in ("/carrito", "/producto/zeuzdnc-touch", "/producto/zeuzdnc-headless", "/producto/izeuz-ios"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        legacy = self.client.get("/producto/zeuzdnc-device")
        self.assertEqual(legacy.status_code, 301)
        self.assertTrue(legacy.headers["Location"].endswith("/producto/zeuzdnc-touch"))

    def test_quotes_still_work_and_ignore_client_prices(self):
        response = self.client.post("/api/quote?region=MX", json={
            "cart": [{"id": "zeuzdnc-touch", "qty": 2, "price": 0.01}]
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["currency"], "MXN")
        self.assertEqual(response.json["totals"]["total"], 20898)

    def test_both_downloads_redirect_to_their_published_assets(self):
        for item in storefront.DOWNLOADS:
            response = self.client.get("/descargas/" + item["id"])
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], item["download_url"])
            if item.get("asset_commit"):
                self.assertRegex(item["asset_commit"], r"^[a-f0-9]{40}$")
                self.assertEqual(response.headers["Location"], "/archivos/" + item["filename"])
                self.assertTrue(item["asset_files"])
            else:
                self.assertEqual(response.headers["Location"],
                    "https://github.com/ElEduardoCR/zeuzagent/releases/download/v"
                    + item["version"] + "/" + item["filename"])
            self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_download_archive_serves_only_listed_files_and_supports_resume(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(storefront, "BASE_DIR", Path(temp)):
            directory = Path(temp) / "data" / "archivos"
            directory.mkdir(parents=True)
            (directory / "hidden.zip").write_bytes(b"private")
            self.assertEqual(self.client.get("/archivos/hidden.zip").status_code, 404)
            for item in storefront.DOWNLOADS:
                if not item.get("asset_commit"):
                    continue
                url = item["download_url"]
                path = directory / item["filename"]
                path.write_bytes(b"short")
                self.assertEqual(self.client.get(url).status_code, 404)
                with path.open("wb") as f:
                    f.write(b"PK")
                    f.truncate(item["size_bytes"])
                with self.client.get(url, headers={"Range": "bytes=0-1"}) as response:
                    self.assertEqual(response.status_code, 206)
                    self.assertEqual(response.data, b"PK")
                    self.assertIn(item["filename"], response.headers["Content-Disposition"])
                    self.assertEqual(response.mimetype, "application/zip")

    def test_windows_instructions_match_the_package(self):
        page = self.client.get("/descargas").text
        windows = next(d for d in storefront.DOWNLOADS if d["id"] == "agent-windows")
        self.assertIn(windows["filename"], page)
        self.assertIn("Versión " + windows["version"], page)
        self.assertIn(windows["size_label"], page)
        self.assertEqual(windows["filename"].endswith(".zip"), bool(windows.get("portable")))
        self.assertEqual("Abrir-ZeuzAgent.cmd" in page, bool(windows.get("portable")))
        if windows.get("portable"):
            self.assertIn("Extraer todo", page)
            self.assertIn("Versión anterior", page)

    def test_download_checksums_are_real_file_attachments(self):
        for item in storefront.DOWNLOADS:
            response = self.client.get("/descargas/" + item["id"] + "/sha256")
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachment;", response.headers["Content-Disposition"])
            self.assertEqual(response.text, item["sha256"] + "  " + item["filename"] + "\n")

    def test_download_ids_cannot_redirect_or_expose_files(self):
        for path in ("/descargas/unknown", "/descargas/.env", "/descargas/unknown/sha256"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_store_alias_and_catalog_remain_available(self):
        for path in ("/tienda", "/catalogo", "/api/products", "/descargas"):
            self.assertEqual(self.client.get(path).status_code, 200)


if __name__ == "__main__":
    unittest.main()
