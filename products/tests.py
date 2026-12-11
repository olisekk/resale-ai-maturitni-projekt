from unittest.mock import Mock, patch
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory

from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import User
from django.db import IntegrityError, connection, transaction
from django.core.management import call_command, CommandError
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from products import ai_engine, services
from products.admin import ProductAdmin
from products.forms import ListingWorkflowForm, ProductMessageForm, ProductRequestForm, UserRegistrationForm
from products.models import GeneratedListing, ListingStatus, Product, ProductMessage, ProductRequest, RequestStatus, Review
from products.views import _seller_listing_summary


class BadUrlRedirectTests(SimpleTestCase):
    def test_invalid_quote_path_redirects_to_home(self):
        response = self.client.get('/%E2%80%9D', follow=False)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')


class AiPriceEstimateTests(SimpleTestCase):
    def test_calculate_estimated_price_stays_inside_ebay_market_range(self):
        estimate = ai_engine.calculate_estimated_price(
            original_price=50,
            condition="Like New",
            description="Rare limited edition sneaker in excellent condition with authentic tags.",
            ebay_avg=120,
            ebay_lowest=90,
            ebay_highest=150,
        )

        self.assertGreaterEqual(estimate, 90)
        self.assertLessEqual(estimate, 150)

    def test_run_ai_generation_uses_market_range_for_estimate(self):
        result = ai_engine.run_ai_generation(
            product_name="Nike Dunk Low",
            category="Sneakers",
            condition="Very Good",
            original_price=70,
            ebay_avg=110,
            ebay_lowest=95,
            ebay_highest=130,
            description="Limited edition sneaker in very good condition.",
        )

        self.assertGreaterEqual(result["estimated_resale_price"], 95)
        self.assertLessEqual(result["estimated_resale_price"], 130)


class EbayTokenTests(SimpleTestCase):
    @patch("products.services.requests.post")
    def test_get_access_token_uses_production_endpoint_by_default(self, mock_post):
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {"access_token": "token-123", "expires_in": 7200}
        mock_post.return_value = mock_response

        with patch("products.services.config", return_value="production"), \
             patch("products.services.cache.get", return_value=None), \
             patch("products.services.cache.set") as mock_cache_set, \
             patch.object(settings, "EBAY_CLIENT_ID", "client-id", create=True), \
             patch.object(settings, "EBAY_CLIENT_SECRET", "client-secret", create=True):
            token = services._get_ebay_access_token()

        self.assertEqual(token, "token-123")
        self.assertEqual(mock_post.call_args[0][0], "https://api.ebay.com/identity/v1/oauth2/token")
        mock_cache_set.assert_called_once()


class EbayPriceCurrencyTests(SimpleTestCase):
    @patch("products.services.requests.get")
    @patch("products.services._get_ebay_access_token", return_value="token-123")
    def test_fetch_ebay_prices_uses_only_euro_market_prices(self, mock_token, mock_get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "itemSummaries": [
                {"price": {"value": "100.00", "currency": "EUR"}},
                {"price": {"value": "200.00", "currency": "USD"}},
                {"price": {"value": "120.00", "currency": "EUR"}},
            ]
        }
        mock_get.return_value = response

        result = services.fetch_ebay_prices("camera")

        self.assertTrue(result["available"])
        self.assertEqual(result["avg"], 110)
        self.assertEqual(result["currency"], "EUR")
        self.assertEqual(
            mock_get.call_args.kwargs["headers"]["X-EBAY-C-MARKETPLACE-ID"],
            "EBAY_DE",
        )

    @patch("products.services.requests.get")
    @patch("products.services._get_ebay_access_token", return_value="token-123")
    def test_fetch_ebay_prices_rejects_results_without_euros(self, mock_token, mock_get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "itemSummaries": [{"price": {"value": "100.00", "currency": "USD"}}]
        }
        mock_get.return_value = response

        result = services.fetch_ebay_prices("camera")

        self.assertFalse(result["available"])
        self.assertIn("EUR", result["error"])


class SecurityBehaviorTests(TestCase):
    def test_logout_requires_post(self):
        self.assertEqual(self.client.get("/logout/").status_code, 405)

    def test_product_request_requires_post(self):
        self.assertEqual(self.client.get("/products/1/request/").status_code, 405)

    def test_ebay_price_refresh_requires_post(self):
        self.assertEqual(self.client.get("/products/1/ebay-check/").status_code, 405)

    def test_login_rejects_external_next_redirect(self):
        User.objects.create_user(username="reseller", password="safe-password-123")

        response = self.client.post(
            "/login/?next=https://example.org/",
            {
                "username": "reseller",
                "password": "safe-password-123",
                "next": "https://example.org/",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/dashboard/")


class RegistrationPasswordValidationTests(TestCase):
    def test_registration_rejects_short_password(self):
        form = UserRegistrationForm(data={
            "username": "new-reseller",
            "email": "reseller@example.com",
            "password": "short",
            "password2": "short",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("password2", form.errors)


class RequestChatAuthorizationTests(TestCase):
    def setUp(self):
        self.requester = User.objects.create_user(username="requester", password="safe-password-123")
        self.product = Product.objects.create(
            name="Camera",
            description="Used camera",
            price=100,
            category="Electronics",
        )
        self.product_request = ProductRequest.objects.create(
            product=self.product,
            requester=self.requester,
            message="Is this still available?",
        )
        self.url = reverse("request_chat", args=[self.product_request.pk])
        self.client.force_login(self.requester)

    def test_requester_can_read_and_send_messages(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

        response = self.client.post(self.url, {"message": "I can collect it tomorrow."})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(ProductMessage.objects.filter(
            request=self.product_request,
            sender=self.requester,
            text="I can collect it tomorrow.",
        ).exists())

    def test_requester_can_list_only_their_own_chats(self):
        other_user = User.objects.create_user(
            username="other",
            password="safe-password-123",
        )
        other_request = ProductRequest.objects.create(
            product=self.product,
            requester=other_user,
            message="Is this available?",
        )

        response = self.client.get(reverse("my_product_requests"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.product.name)
        self.assertContains(response, reverse("request_chat", args=[self.product_request.pk]))
        self.assertNotContains(response, reverse("request_chat", args=[other_request.pk]))

    def test_product_request_redirects_to_chat_after_creation(self):
        response = self.client.post(
            reverse("create_product_request", args=[self.product.pk]),
            {"message": "I am interested."},
        )

        product_request = ProductRequest.objects.get(product=self.product, requester=self.requester)
        self.assertRedirects(
            response,
            reverse("request_chat", args=[product_request.pk]),
        )

    def test_requester_cannot_change_request_status(self):
        self.client.post(self.url, {"status": RequestStatus.CLOSED})

        self.product_request.refresh_from_db()
        self.assertEqual(self.product_request.status, RequestStatus.NEW)

    def test_product_request_rejects_message_longer_than_limit(self):
        other_product = Product.objects.create(
            name="Lens",
            description="Used lens",
            price=50,
            category="Electronics",
        )

        response = self.client.post(
            reverse("create_product_request", args=[other_product.pk]),
            {"message": "x" * 1001},
        )

        self.assertRedirects(response, reverse("product_detail", args=[other_product.pk]))
        self.assertFalse(ProductRequest.objects.filter(product=other_product).exists())

    def test_unrelated_user_cannot_read_request_chat(self):
        other_user = User.objects.create_user(username="other", password="safe-password-123")
        self.client.force_login(other_user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 404)

    def test_staff_can_change_request_status(self):
        staff_user = User.objects.create_user(
            username="staff",
            password="safe-password-123",
            is_staff=True,
        )
        self.client.force_login(staff_user)

        response = self.client.post(self.url, {"status": RequestStatus.CLOSED})

        self.assertEqual(response.status_code, 200)
        self.product_request.refresh_from_db()
        self.assertEqual(self.product_request.status, RequestStatus.CLOSED)

    def test_chat_rejects_messages_longer_than_limit(self):
        response = self.client.post(self.url, {"message": "x" * 2001})

        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProductMessage.objects.filter(request=self.product_request).exists())
        self.assertIn("message", response.context["message_form"].errors)

    def test_request_forms_enforce_message_limits(self):
        self.assertFalse(ProductRequestForm(data={"message": "x" * 1001}).is_valid())
        self.assertFalse(ProductMessageForm(data={"message": "x" * 2001}).is_valid())

    def test_database_rejects_duplicate_request_for_same_product_and_user(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductRequest.objects.create(product=self.product, requester=self.requester)


class ListingFinanceTests(TestCase):
    def test_net_profit_includes_shipping_and_platform_fees(self):
        listing = GeneratedListing(
            original_price=100,
            estimated_resale_price=200,
            shipping_cost=8,
            platform_fee_percent=Decimal("12.50"),
            platform_fee_fixed=2,
        )

        self.assertEqual(listing.net_profit, Decimal("65.00"))
        self.assertEqual(listing.platform_fee_estimate, Decimal("27.00"))

    def test_realized_profit_uses_actual_sale_price(self):
        listing = GeneratedListing(
            original_price=100,
            estimated_resale_price=200,
            shipping_cost=8,
            platform_fee_percent=Decimal("12.50"),
            platform_fee_fixed=2,
            actual_sale_price=180,
        )

        self.assertEqual(listing.realized_net_profit, Decimal("47.50"))

    def test_sold_listing_requires_actual_sale_price(self):
        form = ListingWorkflowForm(data={"status": "sold", "actual_sale_price": "", "notes": ""})

        self.assertFalse(form.is_valid())
        self.assertIn("actual_sale_price", form.errors)


class SellerSummaryTests(TestCase):
    def test_summary_aggregates_only_the_selected_users_listings(self):
        seller = User.objects.create_user(username="seller", password="safe-password-123")
        other_seller = User.objects.create_user(username="other", password="safe-password-123")
        own_listing = GeneratedListing.objects.create(
            owner=seller,
            product_name="Camera",
            product_category="Electronics",
            original_price=100,
            estimated_resale_price=200,
            demand_score="Medium",
            ai_title="Camera listing",
            ai_description="Camera description",
            shipping_cost=8,
            platform_fee_percent=Decimal("12.50"),
            platform_fee_fixed=2,
            status=ListingStatus.SOLD,
            actual_sale_price=180,
            actual_shipping_cost=5,
            actual_platform_fee=Decimal("15.50"),
        )
        GeneratedListing.objects.create(
            owner=other_seller,
            product_name="Other camera",
            product_category="Electronics",
            original_price=1,
            estimated_resale_price=10000,
            demand_score="Medium",
            ai_title="Other listing",
            ai_description="Other description",
        )

        summary = _seller_listing_summary(GeneratedListing.objects.filter(owner=seller))

        self.assertEqual(summary["listing_counts"]["sold"], 1)
        self.assertEqual(summary["projected_profit"], Decimal("0.00"))
        self.assertEqual(summary["realized_profit"], Decimal("59.50"))


class ProductDetailReviewAggregationTests(TestCase):
    def test_review_summary_and_distribution_are_correct(self):
        product = Product.objects.create(
            name="Camera",
            description="Used camera",
            price=100,
            category="Electronics",
        )
        Review.objects.create(product=product, username="one", rating=5, comment="Great")
        Review.objects.create(product=product, username="two", rating=5, comment="Great")
        Review.objects.create(product=product, username="three", rating=2, comment="Okay")

        response = self.client.get(reverse("product_detail", args=[product.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["review_count"], 3)
        self.assertEqual(response.context["avg_rating"], 4.0)
        self.assertEqual(response.context["distribution"][5], {"count": 2, "pct": 67})
        self.assertEqual(response.context["distribution"][2], {"count": 1, "pct": 33})
        self.assertIsInstance(response.context["product_request_form"], ProductRequestForm)


class ProductListQueryTests(TestCase):
    def test_catalog_uses_one_annotated_review_query_for_multiple_products(self):
        for index in range(4):
            Product.objects.create(
                name=f"Camera {index}",
                description="Used camera",
                price=100,
                category="Electronics",
            )

        with CaptureQueriesContext(connection) as captured_queries:
            response = self.client.get(reverse("product_list"))

        self.assertEqual(response.status_code, 200)
        per_product_review_queries = [
            query["sql"]
            for query in captured_queries
            if 'FROM "products_review" WHERE "products_review"."product_id"' in query["sql"]
        ]
        self.assertEqual(per_product_review_queries, [])


class SeedCommandSafetyTests(TestCase):
    @override_settings(DEBUG=False)
    def test_seed_command_refuses_to_run_when_debug_is_disabled(self):
        with self.assertRaisesMessage(CommandError, "nelze seedovat při DEBUG=False"):
            call_command("seed_data")

        self.assertFalse(Product.objects.exists())
        self.assertFalse(Review.objects.exists())


class ProductAdminQueryTests(TestCase):
    def test_review_count_uses_annotated_value_without_extra_queries(self):
        first = Product.objects.create(
            name="First camera", description="Camera", price=100, category="Electronics"
        )
        second = Product.objects.create(
            name="Second camera", description="Camera", price=120, category="Electronics"
        )
        Review.objects.create(product=first, username="one", rating=5, comment="Great")
        Review.objects.create(product=second, username="two", rating=4, comment="Good")
        Review.objects.create(product=second, username="three", rating=5, comment="Great")
        request = RequestFactory().get("/admin/products/product/")
        request.user = User(is_staff=True, is_active=True)
        product_admin = ProductAdmin(Product, admin.site)

        with self.assertNumQueries(1):
            products = list(product_admin.get_queryset(request))
            review_counts = {
                product.name: product_admin.review_count(product) for product in products
            }

        self.assertEqual(review_counts, {"First camera": 1, "Second camera": 2})


class SellerWorkflowIntegrationTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username="workflow-seller", password="safe-password-123")
        self.listing = GeneratedListing.objects.create(
            owner=self.seller,
            product_name="Camera",
            product_category="Electronics",
            original_price=100,
            estimated_resale_price=200,
            demand_score="Medium",
            ai_title="Camera listing",
            ai_description="Camera description",
            shipping_cost=8,
            platform_fee_percent=Decimal("12.50"),
            platform_fee_fixed=2,
        )
        self.client.force_login(self.seller)

    def test_sold_transition_uses_actual_sale_costs(self):
        response = self.client.post(
            reverse("update_ai_listing", args=[self.listing.pk]),
            {
                "status": "sold",
                "actual_sale_price": 180,
                "actual_shipping_cost": 5,
                "actual_platform_fee": "15.50",
                "notes": "Sold after negotiation",
            },
        )

        self.assertRedirects(response, reverse("ai_listing_detail", args=[self.listing.pk]))
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, ListingStatus.SOLD)
        self.assertEqual(self.listing.realized_net_profit, Decimal("59.50"))
        self.assertIsNotNone(self.listing.sold_at)

    def test_inventory_status_update_marks_listing_as_listed(self):
        response = self.client.post(
            reverse("update_ai_listing_status", args=[self.listing.pk]),
            {"status": ListingStatus.LISTED},
        )

        self.assertRedirects(response, reverse("my_ai_listings"))
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, ListingStatus.LISTED)
        self.assertIsNotNone(self.listing.listed_at)

    def test_inventory_status_update_records_sale_price_and_sold_status(self):
        response = self.client.post(
            reverse("update_ai_listing_status", args=[self.listing.pk]),
            {"status": ListingStatus.SOLD, "actual_sale_price": "210"},
        )

        self.assertRedirects(response, reverse("my_ai_listings"))
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, ListingStatus.SOLD)
        self.assertEqual(self.listing.actual_sale_price, 210)
        self.assertEqual(self.listing.realized_net_profit, Decimal("73.75"))
        self.assertIsNotNone(self.listing.sold_at)

    def test_sold_status_without_actual_price_redirects_to_detail(self):
        response = self.client.post(
            reverse("update_ai_listing_status", args=[self.listing.pk]),
            {"status": ListingStatus.SOLD},
        )

        self.assertRedirects(response, reverse("ai_listing_detail", args=[self.listing.pk]))
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, ListingStatus.READY)

    def test_estimated_net_profit_is_sale_estimate_minus_acquisition_cost(self):
        self.listing.original_price = 190
        self.listing.estimated_resale_price = 210
        self.listing.shipping_cost = 0
        self.listing.platform_fee_percent = Decimal("0")
        self.listing.platform_fee_fixed = 0

        self.assertEqual(self.listing.net_profit, Decimal("20.00"))

    def test_inventory_summary_uses_estimated_sale_minus_acquisition_cost(self):
        self.listing.original_price = 190
        self.listing.estimated_resale_price = 210
        self.listing.shipping_cost = 0
        self.listing.platform_fee_percent = Decimal("0")
        self.listing.platform_fee_fixed = 0
        self.listing.save()

        summary = _seller_listing_summary(GeneratedListing.objects.filter(pk=self.listing.pk))

        self.assertEqual(summary["projected_profit"], Decimal("20.00"))

    def test_listing_detail_is_private_to_its_owner(self):
        other_seller = User.objects.create_user(username="not-owner", password="safe-password-123")
        self.client.force_login(other_seller)

        response = self.client.get(reverse("ai_listing_detail", args=[self.listing.pk]))

        self.assertEqual(response.status_code, 404)

    def test_dashboard_and_inventory_render_for_owner(self):
        dashboard = self.client.get(reverse("seller_dashboard"))
        inventory = self.client.get(reverse("my_ai_listings"))

        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Očekávaný čistý zisk")
        self.assertEqual(inventory.status_code, 200)
        self.assertContains(inventory, self.listing.product_name)

    def test_generator_saves_uploaded_photo_and_cost_inputs(self):
        image_bytes = BytesIO()
        Image.new("RGB", (2, 2), color="white").save(image_bytes, format="PNG")
        image_file = SimpleUploadedFile("item.png", image_bytes.getvalue(), content_type="image/png")
        form_data = {
            "product_name": "Canvas trainers",
            "product_category": "Sneakers",
            "condition": "Good",
            "description": "Clean pair, size 40.",
            "original_price": 50,
            "shipping_cost": 4,
            "platform_fee_percent": "10.00",
            "platform_fee_fixed": 1,
            "selling_platform": "vinted",
            "image": image_file,
        }

        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root), \
             patch("products.views.fetch_ebay_prices", return_value={"available": False}):
            response = self.client.post(reverse("generate_listing"), form_data)
            listing = GeneratedListing.objects.get(product_name="Canvas trainers")

            self.assertRedirects(response, reverse("ai_listing_detail", args=[listing.pk]))
            self.assertTrue(listing.image.storage.exists(listing.image.name))
            self.assertEqual(listing.shipping_cost, 4)
            self.assertEqual(listing.platform_fee_percent, Decimal("10.00"))

    def test_public_catalog_is_paginated(self):
        for index in range(13):
            Product.objects.create(
                name=f"Product {index}",
                description="Catalog test product",
                price=20,
                category="Electronics",
            )

        response = self.client.get(reverse("product_list"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.num_pages, 2)
        self.assertEqual(len(response.context["products"]), 12)


class AdminDashboardTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin1", password="pw-Test-12345", is_staff=True)
        self.seller = User.objects.create_user("prodejce", password="pw-Test-12345")
        self.sold = GeneratedListing.objects.create(
            owner=self.seller, product_name="=HYPERLINK(\"x\")", product_category="Electronics",
            original_price=100, estimated_resale_price=150, demand_score="High",
            ai_title="t", ai_description="d", status=ListingStatus.SOLD,
            actual_sale_price=160, actual_shipping_cost=10, actual_platform_fee=Decimal("5.00"),
            selling_platform="vinted",
        )
        GeneratedListing.objects.create(
            owner=self.seller, product_name="Rozpracováno", product_category="Fashion",
            original_price=20, estimated_resale_price=40, demand_score="Low",
            ai_title="t", ai_description="d",
        )

    def test_dashboard_requires_staff(self):
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)
        self.client.force_login(self.seller)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)

    def test_stats_use_realized_profit(self):
        from products.admin_stats import build_admin_stats
        stats = build_admin_stats()
        # 160 - 100 - 10 - 5 = 45
        self.assertEqual(stats["profit"], Decimal("45.00"))
        self.assertEqual(stats["revenue"], Decimal("160.00"))
        self.assertEqual(stats["listing_counts"]["sold"], 1)
        self.assertEqual(stats["sell_through"], 50)
        self.assertEqual(stats["top_users"][0]["name"], "prodejce")
        self.assertEqual(len(stats["chart"]["labels"]), 12)

    def test_all_export_is_staff_only_and_escapes_formulas(self):
        url = reverse("export_all_listings_csv")
        self.client.force_login(self.seller)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("'=HYPERLINK", body)

    def test_my_export_contains_only_own_items(self):
        other = User.objects.create_user("jiny", password="pw-Test-12345")
        GeneratedListing.objects.create(
            owner=other, product_name="Cizi vec", product_category="Fashion",
            original_price=1, estimated_resale_price=2, demand_score="Low",
            ai_title="t", ai_description="d",
        )
        self.client.force_login(self.seller)
        body = self.client.get(reverse("export_my_listings_csv")).content.decode("utf-8")
        self.assertIn("Rozpracováno", body)
        self.assertNotIn("Cizi vec", body)


# ── Validace odhadu ───────────────────────────────────────────────────────────

class ValidateEstimatesTests(SimpleTestCase):
    def test_metrics_are_computed_from_reference_prices(self):
        from products.management.commands.validate_estimates import evaluate, summarize
        rows = [
            {"name": "A", "category": "Sneakers", "condition": "Good", "original_price": "50",
             "reference_price": "100", "ebay_avg": "100", "ebay_lowest": "80", "ebay_highest": "120"},
            {"name": "B", "category": "Fashion", "condition": "Good", "original_price": "20",
             "reference_price": "", "ebay_avg": "", "ebay_lowest": "", "ebay_highest": ""},
        ]
        results, skipped = evaluate(rows)
        self.assertEqual(skipped, 1)
        self.assertEqual(len(results), 1)
        expected = ai_engine.calculate_estimated_price(50, "Good", ebay_avg=100, ebay_lowest=80, ebay_highest=120)
        self.assertEqual(results[0]["estimate"], expected)
        summary = summarize(results)
        self.assertAlmostEqual(summary["mae"], abs(expected - 100))
        self.assertAlmostEqual(summary["mape"], abs(expected - 100))
        self.assertEqual(results[0]["method"], "ebay")

    def test_rules_only_estimates_are_reproducible(self):
        from products.management.commands.validate_estimates import evaluate
        rows = [{"name": "A", "category": "Fashion", "condition": "Good", "original_price": "30", "reference_price": "60"}]
        self.assertEqual(evaluate(rows)[0][0]["estimate"], evaluate(rows)[0][0]["estimate"])

    def test_generation_records_estimate_method_and_version(self):
        ebay = ai_engine.run_ai_generation("Nike", "Sneakers", "Good", 50, ebay_avg=90, ebay_lowest=70, ebay_highest=110)
        local = ai_engine.run_ai_generation("Nike", "Sneakers", "Good", 50)
        self.assertEqual(ebay["estimate_method"], "ebay_market")
        self.assertEqual(local["estimate_method"], "local_rules")
        self.assertEqual(local["algorithm_version"], ai_engine.ALGORITHM_VERSION)


# ── Odolnost eBay integrace ───────────────────────────────────────────────────

class EbayFailureHandlingTests(SimpleTestCase):
    @patch("products.services._get_ebay_access_token", return_value=None)
    def test_missing_credentials_return_unavailable(self, _token):
        self.assertFalse(services.fetch_ebay_prices("Nike")["available"])

    @patch("products.services.requests.get", side_effect=services.requests.exceptions.Timeout)
    @patch("products.services._get_ebay_access_token", return_value="token")
    def test_timeout_does_not_raise(self, _token, _get):
        result = services.fetch_ebay_prices("Nike")
        self.assertFalse(result["available"])
        self.assertIn("timed out", result["error"])

    @patch("products.services.requests.get")
    @patch("products.services._get_ebay_access_token", return_value="token")
    def test_http_error_and_empty_results_do_not_raise(self, _token, mock_get):
        response = Mock()
        response.raise_for_status.side_effect = services.requests.exceptions.HTTPError(response=Mock(status_code=500))
        mock_get.return_value = response
        self.assertFalse(services.fetch_ebay_prices("Nike")["available"])
        empty = Mock(); empty.raise_for_status.return_value = None; empty.json.return_value = {"itemSummaries": [], "total": 0}
        mock_get.return_value = empty
        self.assertFalse(services.fetch_ebay_prices("Nike")["available"])


# ── Veřejné tržiště, oblíbené a nahlášení ─────────────────────────────────────

class MarketplaceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("prodejce", password="pw-Test-12345")
        self.buyer = User.objects.create_user("kupec", password="pw-Test-12345")
        base = dict(product_category="Sneakers", original_price=40, estimated_resale_price=90,
                    demand_score="High", ai_title="Titulek", ai_description="Popis")
        self.public = GeneratedListing.objects.create(
            owner=self.owner, product_name="Verejna vec", status=ListingStatus.LISTED, is_public=True,
            notes="SOUKROMA-POZNAMKA", **base)
        self.private = GeneratedListing.objects.create(
            owner=self.owner, product_name="Soukroma vec", status=ListingStatus.LISTED, is_public=False, **base)
        self.ready = GeneratedListing.objects.create(
            owner=self.owner, product_name="Pripravena vec", status=ListingStatus.READY, **base)

    def test_marketplace_shows_only_public_listed_items(self):
        body = self.client.get(reverse("marketplace_listings")).content.decode()
        self.assertIn("Verejna vec", body)
        self.assertNotIn("Soukroma vec", body)
        self.assertNotIn("Pripravena vec", body)

    def test_public_detail_does_not_leak_private_data(self):
        body = self.client.get(reverse("public_listing_detail", args=[self.public.pk])).content.decode()
        self.assertNotIn("SOUKROMA-POZNAMKA", body)
        self.assertNotIn("40 €", body)  # pořizovací cena zůstává soukromá

    def test_non_public_detail_is_404(self):
        self.assertEqual(self.client.get(reverse("public_listing_detail", args=[self.private.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("public_listing_detail", args=[self.ready.pk])).status_code, 404)

    def test_sold_listing_disappears_from_marketplace(self):
        self.public.status = ListingStatus.SOLD; self.public.is_public = False; self.public.save()
        self.assertNotIn("Verejna vec", self.client.get(reverse("marketplace_listings")).content.decode())

    def test_favorite_requires_login_and_toggles(self):
        url = reverse("toggle_favorite_listing", args=[self.public.pk])
        self.assertEqual(self.client.post(url).status_code, 302)  # anonym -> přihlášení
        self.assertEqual(self.public.favorited_by.count() if hasattr(self.public, "favorited_by") else 0, 0)
        self.client.force_login(self.buyer)
        self.client.post(url)
        self.assertTrue(self.buyer.favorite_listings.filter(listing=self.public).exists())
        self.client.post(url)
        self.assertFalse(self.buyer.favorite_listings.filter(listing=self.public).exists())

    def test_owner_cannot_favorite_own_listing(self):
        self.client.force_login(self.owner)
        self.client.post(reverse("toggle_favorite_listing", args=[self.public.pk]))
        self.assertFalse(self.owner.favorite_listings.exists())

    def test_favorites_page_lists_only_still_listed_items(self):
        from products.models import FavoriteListing
        FavoriteListing.objects.create(user=self.buyer, listing=self.public)
        self.client.force_login(self.buyer)
        self.assertIn("Verejna vec", self.client.get(reverse("favorite_listings")).content.decode())
        self.public.status = ListingStatus.SOLD; self.public.is_public = False; self.public.save()
        self.assertNotIn("Verejna vec", self.client.get(reverse("favorite_listings")).content.decode())

    def test_report_is_created_once_and_not_for_own_listing(self):
        from products.models import ListingReport
        url = reverse("report_public_listing", args=[self.public.pk])
        self.client.force_login(self.buyer)
        self.client.post(url, {"reason": "spam", "details": "x"})
        self.client.post(url, {"reason": "spam", "details": "x"})
        self.assertEqual(ListingReport.objects.filter(listing=self.public).count(), 1)
        self.client.force_login(self.owner)
        self.client.post(url, {"reason": "spam"})
        self.assertEqual(ListingReport.objects.filter(listing=self.public).count(), 1)

    def test_report_rejects_invalid_reason_and_enforces_hourly_limit(self):
        from products.models import ListingReport
        self.client.force_login(self.buyer)
        self.client.post(reverse("report_public_listing", args=[self.public.pk]), {"reason": "neexistuje"})
        self.assertEqual(ListingReport.objects.count(), 0)
        base = dict(product_category="Fashion", original_price=1, estimated_resale_price=2, demand_score="Low",
                    ai_title="t", ai_description="d", status=ListingStatus.LISTED, is_public=True)
        for i in range(6):
            item = GeneratedListing.objects.create(owner=self.owner, product_name=f"Vec {i}", **base)
            self.client.post(reverse("report_public_listing", args=[item.pk]), {"reason": "spam"})
        self.assertEqual(ListingReport.objects.filter(reporter=self.buyer).count(), 5)

    def test_seller_profile_lists_only_public_items(self):
        body = self.client.get(reverse("seller_profile", args=[self.owner.pk])).content.decode()
        self.assertIn("Verejna vec", body)
        self.assertNotIn("Soukroma vec", body)


# ── Vlastnictví záznamů ───────────────────────────────────────────────────────

class OwnershipTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("vlastnik", password="pw-Test-12345")
        self.intruder = User.objects.create_user("cizi", password="pw-Test-12345")
        self.listing = GeneratedListing.objects.create(
            owner=self.owner, product_name="Tajna vec 777", product_category="Fashion", original_price=10,
            estimated_resale_price=20, demand_score="Low", ai_title="t", ai_description="d")

    def test_other_user_cannot_view_change_or_delete_listing(self):
        self.client.force_login(self.intruder)
        pk = self.listing.pk
        self.assertEqual(self.client.get(reverse("ai_listing_detail", args=[pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("update_ai_listing", args=[pk]), {"status": "listed"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("update_ai_listing_status", args=[pk]), {"status": "listed"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("delete_ai_listing", args=[pk])).status_code, 404)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, ListingStatus.READY)
        self.assertTrue(GeneratedListing.objects.filter(pk=pk).exists())

    def test_inventory_shows_only_own_items(self):
        self.client.force_login(self.intruder)
        self.assertNotIn("Tajna vec 777", self.client.get(reverse("my_ai_listings")).content.decode())


# ── Celý scénář: registrace → nabídka → tržiště → prodej → statistiky ─────────

class EndToEndScenarioTests(TestCase):
    @patch("products.views.fetch_ebay_prices", return_value={"available": False, "error": "výpadek"})
    def test_full_reseller_workflow(self, _ebay):
        # 1) registrace a přihlášení
        self.client.post(reverse("register"), {"username": "reseller", "email": "r@example.cz",
                                               "password": "Silne-heslo-98765", "password2": "Silne-heslo-98765"})
        self.assertTrue(self.client.login(username="reseller", password="Silne-heslo-98765"))
        # 2) vygenerování nabídky (eBay nedostupné, aplikace musí fungovat dál)
        response = self.client.post(reverse("generate_listing"), {
            "product_name": "Nike Air Max 90", "product_category": "Sneakers", "condition": "Good",
            "original_price": 50, "shipping_cost": 5, "platform_fee_percent": "5", "platform_fee_fixed": 0,
            "selling_platform": "vinted"})
        listing = GeneratedListing.objects.get(owner__username="reseller")
        self.assertRedirects(response, reverse("ai_listing_detail", args=[listing.pk]))
        self.assertEqual(listing.estimate_method, "local_rules")
        self.assertGreaterEqual(listing.estimated_resale_price, 55)
        # 3) vystavení na veřejném tržišti
        self.client.post(reverse("update_ai_listing", args=[listing.pk]), {"status": "listed", "is_public": "on"})
        listing.refresh_from_db()
        self.assertTrue(listing.is_public)
        self.assertIn("Nike Air Max 90", self.client.get(reverse("marketplace_listings")).content.decode())
        # 4) prodej se skutečnými hodnotami
        self.client.post(reverse("update_ai_listing", args=[listing.pk]), {
            "status": "sold", "actual_sale_price": 100, "actual_shipping_cost": 6, "actual_platform_fee": "5.00"})
        listing.refresh_from_db()
        self.assertEqual(listing.status, ListingStatus.SOLD)
        self.assertFalse(listing.is_public)
        self.assertEqual(listing.realized_net_profit, Decimal("39.00"))  # 100 - 50 - 6 - 5
        self.assertNotIn("Nike Air Max 90", self.client.get(reverse("marketplace_listings")).content.decode())
        # 5) export a statistiky správce
        self.assertIn("Nike Air Max 90", self.client.get(reverse("export_my_listings_csv")).content.decode())
        admin = User.objects.create_user("spravce", password="pw-Test-12345", is_staff=True)
        self.client.force_login(admin)
        from products.admin_stats import build_admin_stats
        stats = build_admin_stats()
        self.assertEqual(stats["profit"], Decimal("39.00"))
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)


class MedianAndSummaryExportTests(TestCase):
    def test_estimate_uses_median_when_available(self):
        skewed = ai_engine.calculate_estimated_price(50, "Like New", ebay_avg=200, ebay_median=100, ebay_lowest=50, ebay_highest=400)
        self.assertEqual(skewed, 100)

    @patch("products.services.requests.get")
    @patch("products.services._get_ebay_access_token", return_value="token")
    def test_fetch_ebay_prices_returns_median(self, _token, mock_get):
        response = Mock(); response.raise_for_status.return_value = None
        response.json.return_value = {"itemSummaries": [{"price": {"currency": "EUR", "value": v}} for v in ("10", "12", "200")]}
        mock_get.return_value = response
        result = services.fetch_ebay_prices("Nike")
        self.assertEqual(result["median"], 12)
        self.assertEqual(result["avg"], 74)

    def test_summary_export_aggregates_only_own_sold_items(self):
        me = User.objects.create_user("ja", password="pw-Test-12345")
        other = User.objects.create_user("on", password="pw-Test-12345")
        base = dict(product_category="Fashion", estimated_resale_price=50, demand_score="Low", ai_title="t", ai_description="d", status=ListingStatus.SOLD)
        GeneratedListing.objects.create(owner=me, product_name="A", original_price=20, actual_sale_price=60, actual_shipping_cost=5, actual_platform_fee=Decimal("5.00"), **base)
        GeneratedListing.objects.create(owner=other, product_name="B", original_price=1, actual_sale_price=999, **base)
        self.client.force_login(me)
        body = self.client.get(reverse("export_my_summary_csv")).content.decode("utf-8")
        self.assertIn(";1;60;20;30", body)  # 60 - 20 - 5 - 5
        self.assertNotIn("999", body)
