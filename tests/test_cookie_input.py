import unittest

from lib.cookie_input import CookieInputError, cookie_from_input


class CookieInputTests(unittest.TestCase):
    def test_raw_cookie_and_header_prefix_preserve_json_values(self):
        value = 'session=abc; preferences={"country":"IN","note":"it\'s good"}'
        self.assertEqual(cookie_from_input(value), value)
        self.assertEqual(cookie_from_input("Cookie: " + value), value)

    def test_chrome_bash_header_and_apostrophe_escape(self):
        command = r'''curl 'https://www.flipkart.com/api/4/page/fetch' \
  -H 'accept: */*' \
  -H 'Cookie: session=abc; author=it'\''s; prefs={"language":"en"}' \
  --data-raw '{"pageUri":"/product?pid=test"}' '''
        self.assertEqual(cookie_from_input(command), 'session=abc; author=it\'s; prefs={"language":"en"}')

    def test_chrome_b_cookie_and_separate_referer_header(self):
        command = '''curl https://www.flipkart.com/ -H 'Referer: https://another.example/' --cookie 'session=abc; extra=xyz' '''
        self.assertEqual(cookie_from_input(command), 'session=abc; extra=xyz')

    def test_chrome_cmd_carets_quoted_json_ampersand_and_apostrophe(self):
        command = r'''curl ^"https://www.flipkart.com/api/4/page/fetch^" ^
  -H ^"accept: */*^" ^
  -b ^"session=a^&b; prefs=^{^\^"language^\^":^\^"en^\^"^}; author=it's^" ^
  --data-raw ^"^{^\^"pageUri^\^":^\^"/product^\^"^}^"'''
        self.assertEqual(cookie_from_input(command), 'session=a&b; prefs={"language":"en"}; author=it\'s')

    def test_native_curl_powershell_continuation_and_escaped_quotes(self):
        command = '''curl.exe "https://www.flipkart.com/" `
  -H "Cookie: session=abc; prefs={`"language`":`"en`"}"'''
        self.assertEqual(cookie_from_input(command), 'session=abc; prefs={"language":"en"}')

    def test_long_url_and_attached_cookie_options(self):
        self.assertEqual(cookie_from_input("curl --url=https://www.flipkart.com/ --cookie=session=abc"), "session=abc")
        self.assertEqual(cookie_from_input("curl --url https://api.flipkart.com/ '-HCookie: session=abc'"), "session=abc")

    def test_cookie_files_commands_other_domains_and_header_injection_are_rejected(self):
        commands = [
            "curl https://www.flipkart.com/ -b cookies.txt",
            "curl https://www.flipkart.com/ -b @cookies.txt",
            "curl https://www.flipkart.com/ -H 'accept: */*'",
            "curl https://flipkart.com.attacker.example/ -b 'session=private-secret'",
            "curl https://notflipkart.com/ -b 'session=private-secret'",
            "curl http://www.flipkart.com/ -b 'session=private-secret'",
            "curl https://user:password@www.flipkart.com/ -b 'session=private-secret'",
            "curl https://www.flipkart.com/ -b 'session=private-secret' ; echo private-secret",
            "session=private-secret\r\nX-Header: injected",
            "session=private-secret\n",
            "curl https://www.flipkart.com/ -b 'session=private-secret\r\nX-Header: injected'",
            "Invoke-WebRequest -Uri https://www.flipkart.com/",
        ]
        for command in commands:
            with self.subTest(command=command):
                with self.assertRaises(CookieInputError) as context:
                    cookie_from_input(command)
                self.assertNotIn("private-secret", str(context.exception))


if __name__ == "__main__":
    unittest.main()
