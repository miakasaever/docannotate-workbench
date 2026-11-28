"""Optional real Chromium checks using generated pages and local workspaces."""
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
import unittest

from docannotate.cli import demo
from docannotate.note_store import NoteReviewStore
from docannotate.server import AnnotationStore, make_handler
from docannotate.tree_server import make_handler as hierarchy_handler
from docannotate.tree_store import TreeReviewStore


@unittest.skipUnless(os.environ.get('DOCANNOTATE_CHROMIUM'), 'set DOCANNOTATE_CHROMIUM and install browser test extras')
class BrowserTests(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import expect, sync_playwright
        self.expect = expect
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = self.root = Path(scratch.name)
        demo(root/'demo')
        self.store = NoteReviewStore(root/'demo/package',root/'reviews')
        http = ThreadingHTTPServer(('127.0.0.1',0),make_handler(AnnotationStore(root/'ocr'),self.store))
        worker = Thread(target=http.serve_forever,daemon=True)
        worker.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        self.base = f'http://127.0.0.1:{http.server_port}'
        session = sync_playwright().start()
        self.addCleanup(session.stop)
        self.browser = session.chromium.launch(executable_path=os.environ['DOCANNOTATE_CHROMIUM'],
                                               args=['--no-sandbox','--no-proxy-server'])
        self.addCleanup(self.browser.close)

    def page(self):
        tab = self.browser.new_page(accept_downloads=True)
        self.addCleanup(tab.close)
        tab.goto(self.base)
        self.expect(tab.locator('#text')).to_be_enabled()
        return tab

    def wait_until(self, tab, condition):
        # Chromium's strict source policy permits CDP evaluation. Playwright's
        # wait_for_function string poller uses eval and trips that policy.
        deadline = monotonic()+10
        while not tab.evaluate(condition):
            if monotonic() >= deadline:
                self.fail('Browser did not reach ' + condition)
            tab.wait_for_timeout(25)

    def test_failed_save_shows_retry_and_preserves_local_draft(self):
        tab = self.page()
        api = '**/api/notes/pages/page-1'
        def fail_put(route):
            if route.request.method == 'PUT':
                route.fulfill(status=500,json={'error':'WRITE_FAILED'})
            else:
                route.continue_()
        tab.route(api,fail_put)
        tab.locator('#text').fill('保留的中文草稿')
        self.expect(tab.locator('#recovery')).to_be_visible()
        self.expect(tab.locator('#text')).to_have_value('保留的中文草稿')
        self.assertEqual(self.store.get('page-1')['revision'],0)
        tab.unroute(api)
        tab.locator('#recover-save').click()
        self.expect(tab.locator('#recovery')).to_be_hidden()
        self.assertEqual(self.store.get('page-1')['packet']['regions'][0]['text'],'保留的中文草稿')

    def test_second_tab_conflict_offers_backup_instead_of_overwriting(self):
        first, second = self.page(), self.page()
        first.locator('#text').fill('甲保存的文字')
        self.expect(first.locator('#save-status')).to_have_attribute('data-state','saved')
        second.locator('#text').fill('乙的未保存草稿')
        self.expect(second.locator('#recover-reload')).to_be_visible()
        self.expect(second.locator('#recover-save')).to_be_hidden()
        self.expect(second.locator('#save-status')).to_have_text('版本冲突')
        self.expect(second.locator('#text')).to_have_value('乙的未保存草稿')
        with second.expect_download() as receipt:
            second.locator('#recover-backup').click()
        self.assertIn('unsaved',receipt.value.suggested_filename)
        self.assertEqual(self.store.get('page-1')['packet']['regions'][0]['text'],'甲保存的文字')

    def test_hierarchy_drag_cancels_on_escape_and_page_switch(self):
        source = self.root/'demo/hierarchy-package'
        store = TreeReviewStore(source,self.root/'tree')
        http = ThreadingHTTPServer(('127.0.0.1',0),hierarchy_handler(store))
        thread = Thread(target=http.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        tab = self.browser.new_page(viewport={'width':1360,'height':920})
        self.addCleanup(tab.close)
        tab.goto(f'http://127.0.0.1:{http.server_port}')
        self.wait_until(tab, "typeof imageReady !== 'undefined' && imageReady")
        count = len(store.get('demo')['packet']['nodes'])

        def start_drag():
            tab.locator('#draw-new').click()
            box = tab.locator('#overlay').bounding_box()
            x,y = box['x']+30,box['y']+30
            tab.mouse.move(x,y)
            tab.mouse.down()
            tab.mouse.move(x+65,y+45,steps=4)

        start_drag()
        tab.keyboard.press('Escape')
        tab.mouse.up()
        self.expect(tab.locator('#overlay .preview')).to_have_count(0)
        self.assertEqual(len(store.get('demo')['packet']['nodes']),count)
        start_drag()
        tab.locator('#pages').select_option('1',force=True)
        self.wait_until(tab, 'imageReady && pageNumber === 1')
        tab.mouse.up()
        self.expect(tab.locator('#overlay .preview')).to_have_count(0)
        self.assertEqual(len(store.get('demo')['packet']['nodes']),count)
        start_drag()
        tab.mouse.up()
        self.wait_until(tab, '!window.treeReview.busy && !window.treeReview.dirty')
        recorded = store.get('demo')['packet']['nodes']
        self.assertEqual(len(recorded),count+1)
        self.assertEqual(recorded[-1]['page'],1)


if __name__ == '__main__':
    unittest.main()
