"""External link status checks can be switched off (checkExternalLinks).

With external crawling off, the crawler still HEAD-checks every external link
so the External tab shows a status. A staging copy whose markup links to the
live site must be able to send nothing there, so checkExternalLinks=False
stops those requests. Images are assets of the page and are always checked.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.crawler import WebCrawler  # noqa: E402
from src.settings_manager import SettingsManager  # noqa: E402

LINKS = [
    {'target_url': 'https://www.live-site.example/', 'placement': 'content', 'is_internal': False},
    {'target_url': 'http://127.0.0.1:9/about/', 'placement': 'content', 'is_internal': True},
    {'target_url': 'mailto:a@b.example', 'placement': 'content', 'is_internal': False},
]


def probed(config):
    crawler = WebCrawler.__new__(WebCrawler)
    crawler.config = config
    calls = []
    crawler._head_check_links = lambda links, depth=0, link_check_only=False: calls.extend(
        l['target_url'] for l in links)
    crawler._apply_image_sizes = lambda result: None
    crawler._head_check_new_links(LINKS, {}, 0)
    return calls


failed = 0


def check(name, got, want):
    global failed
    ok = got == want
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name} - {got}" + ('' if ok else f' (want {want})'))


check('default: the external link is HEAD-checked (positive control)',
      probed({'crawl_external': False}), ['https://www.live-site.example/'])
check('checkExternalLinks on: the external link is HEAD-checked',
      probed({'crawl_external': False, 'check_external_links': True}), ['https://www.live-site.example/'])
check('checkExternalLinks off: nothing is sent to another host',
      probed({'crawl_external': False, 'check_external_links': False}), [])

defaults = SettingsManager.__new__(SettingsManager)._get_default_settings()
check('the setting defaults to on, keeping upstream behaviour', defaults.get('checkExternalLinks'), True)

manager = SettingsManager.__new__(SettingsManager)
manager.current_settings = dict(defaults, checkExternalLinks=False)
check('the setting reaches the crawler config',
      manager.get_crawler_config().get('check_external_links'), False)

print(f"\n  {5 - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
