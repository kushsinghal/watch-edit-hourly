import copy
import unittest

from lib.flipkart import AuthenticationRequired, CheckUnavailable, check, parse_offer


PID = "WATHHY6NR8ZBWDDC"
LID = "LST" + PID + "VJX5IK"
CANDIDATE = {"productId": PID, "listingId": LID, "title": "Sonata watch"}


def response_body():
    return {
        "SESSION": {"isLoggedIn": True},
        "RESPONSE": {
            "pageData": {
                "pageContext": {"fdpEventTracking": {"events": {"psi": {
                    "pls": {"listingId": LID, "availabilityStatus": "IN_STOCK", "isAvailable": True},
                    "ppd": {"finalPrice": 1000, "mrp": 1500},
                }}}},
                "seoData": {"schema": [{"name": "Sonata Aura Watch"}],
                            "seo": {"ogImage": "https://rukminim1.flixcart.com/image/watch.jpg"}},
            },
            "slots": [
                {"widget": {"widgetName": "ADDITIONAL_BENEFITS"}, "text": "990 SuperCoins cashback"},
                {"seller_title": {"value": {"label_0": {"value": {"text": "Wizrob Fashion"}}}}},
            ],
        },
    }


class ParserTests(unittest.TestCase):
    def test_exact_signed_in_offer_uses_its_own_price_and_direct_url(self):
        item = parse_offer(response_body(), CANDIDATE, "110001")
        self.assertEqual(item["id"], LID)
        self.assertEqual(item["pct"], 99)
        self.assertEqual(item["coins"], 990)
        self.assertEqual(item["seller"], "Wizrob Fashion")
        self.assertEqual(item["url"], f"https://www.flipkart.com/product/p/itme?pid={PID}&lid={LID}")
        self.assertIn("verifiedAt", item)

    def test_another_listing_and_recommendations_never_supply_offer_evidence(self):
        body = response_body()
        body["RESPONSE"]["pageData"]["pageContext"]["fdpEventTracking"]["events"]["psi"]["pls"]["listingId"] = "LST" + PID + "OTHER1"
        self.assertIsNone(parse_offer(body, CANDIDATE, "110001"))
        body = response_body()
        body["RESPONSE"]["slots"][0]["widget"]["widgetName"] = "RECOMMENDED_PRODUCTS"
        self.assertIsNone(parse_offer(body, CANDIDATE, "110001"))

    def test_product_gallery_and_watch_specs_use_the_verified_product_schema(self):
        body = response_body()
        first = "https://rukminim1.flixcart.com/image/front.jpg"
        side = "https://rukminim1.flixcart.com/image/side.jpg"
        body["RESPONSE"]["pageData"]["seoData"]["schema"] = [
            {"@type": "BreadcrumbList", "image": ["https://rukminim1.flixcart.com/image/unrelated.jpg"]},
            {"@type": "Product", "name": "Sonata Aura Watch", "image": [first, {"contentUrl": side}, first, "https://other.invalid/image.jpg"],
             "additionalProperty": [{"name": "Movement Type", "value": "Quartz"},
                                    {"name": "Glass Type", "value": "Mineral"},
                                    {"name": "Other property", "value": "Not used"}]},
        ]
        item = parse_offer(body, CANDIDATE, "110001")
        self.assertEqual(item["gallery"], [first, side])
        self.assertEqual(item["specs"], {"movement": "Quartz", "glass": "Mineral"})

    def test_expired_session_cannot_publish_reward(self):
        body = response_body()
        body["SESSION"]["isLoggedIn"] = False
        with self.assertRaises(AuthenticationRequired):
            parse_offer(body, CANDIDATE, "110001")

    def test_below_threshold_and_out_of_stock_withdraw(self):
        body = response_body()
        body["RESPONSE"]["slots"][0]["text"] = "449 SuperCoins cashback"
        self.assertIsNone(parse_offer(body, CANDIDATE, "110001"))
        body = response_body()
        body["RESPONSE"]["pageData"]["pageContext"]["fdpEventTracking"]["events"]["psi"]["pls"]["availabilityStatus"] = "OUT_OF_STOCK"
        self.assertIsNone(parse_offer(body, CANDIDATE, "110001"))


class RequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_targets_exact_listing_and_configured_pin(self):
        requests = []

        class Response:
            status_code = 200

            def json(self):
                return response_body()

        class Client:
            async def post(self, url, **kwargs):
                requests.append((url, kwargs))
                return Response()

        item = await check(Client(), CANDIDATE, "400001")
        self.assertIsNotNone(item)
        self.assertIn("lid=" + LID, requests[0][1]["json"]["pageUri"])
        self.assertEqual(requests[0][1]["json"]["locationContext"], {"pincode": "400001"})

    async def test_network_failure_remains_unknown(self):
        class Client:
            async def post(self, url, **kwargs):
                raise TimeoutError("timeout")

        with self.assertRaises(CheckUnavailable):
            await check(Client(), copy.deepcopy(CANDIDATE), "110001")


if __name__ == "__main__":
    unittest.main()
