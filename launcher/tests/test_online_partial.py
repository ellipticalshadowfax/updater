import os
import unittest

from launcher.tests.support import H
from launcher.tests.test_online import Base

BIG = "Video/480p/big.mp4"


class PartialInLauncher(Base):
    def setUp(self):
        self.build()
        src = self.env.source()
        H.write(os.path.join(src, "placeholder-video-480p", "big.mp4"), bytes(bytearray(i & 255 for i in range(200000))))
        self.build(source=src)

    def cut(self, rel, at):
        L = self.launcher()
        url = "/store/" + self.env.entry(self.pack, rel)["h"]
        self.onion.cut[url] = at
        self.fetcher.fetcher_kwargs = {"retries": 0}
        return L, url

    def check_language(self, lang, word):
        L, url = self.cut(BIG, 50000)
        L.set_language(lang)
        r = L.online_apply(L.online_preview().value)
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertTrue(r.value.partial)
        text = " ".join(r.value.lines)
        self.assertIn(word, text)
        self.assertNotIn("import.", text)
        self.assertNotIn(L.t("import.done"), r.value.lines)
        self.assertTrue(os.path.isfile(os.path.join(L.config.library, *H.ROME.split("/"))))
        self.assertTrue(os.path.isfile(os.path.join(L.config.fetch_dir, "partial", url[7:] + ".part")))
        self.onion.requests[:] = []
        done = L.online_apply(L.online_preview().value)
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertFalse(done.value.partial)
        left = ["/store/" + self.env.entry(self.pack, x)["h"] for x in r.value.result.missing]
        self.assertIn(url, left)
        self.assertEqual(sorted(self.store_requests()), sorted(left))   # only what had not arrived
        self.assertFalse(os.path.exists(L.config.fetch_dir))

    def test_english_message_then_resume(self):
        self.check_language("en", "next time")

    def test_spanish_message_then_resume(self):
        self.check_language("es", "próxima vez")

    def test_a_drop_before_anything_arrives_is_still_the_offline_error(self):
        L, _url = self.cut(H.ROME, 1)
        for e in self.env.manifest(self.pack)["files"]:                  # every file drops: nothing to salvage
            self.onion.cut["/store/" + e["h"]] = 1
        r = L.online_apply(L.online_preview().value)
        self.assertEqual(r.error.key, "offline")


if __name__ == "__main__":
    unittest.main()
