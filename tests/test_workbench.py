import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from docannotate.cli import add_images, demo
from docannotate.importer import pack
from docannotate.note_contracts import ReviewRequest, RevisionConflict, sha_text
from docannotate.note_store import NoteReviewStore
from docannotate.server import AnnotationStore
from docannotate.tree_contracts import ReviewError, validate_packet
from docannotate.tree_store import TreeReviewStore


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.demo = self.root / 'demo'
        demo(self.demo)

    @property
    def manifest(self):
        return self.demo/'source/manifest.json'

    def test_packages_remain_portable_after_relocation(self):
        source = self.demo/'hierarchy-package'
        moved = self.root/'moved'
        source.rename(moved)
        store = TreeReviewStore(moved,self.root/'reviews')
        self.assertEqual(store.image('demo',0),(self.demo/'source/page-1.png').read_bytes())
        self.assertEqual(len(store.source('demo')['pages']),2)

    def test_invalid_late_page_does_not_publish_a_partial_package(self):
        raw = json.loads(self.manifest.read_bytes())
        raw['documents'][0]['pages'][1]['image'] = 'missing.png'
        self.manifest.write_text(json.dumps(raw),encoding='utf-8')
        target = self.root/'failed'
        with self.assertRaises(OSError):
            pack(self.manifest,target,'notes')
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob('.docannotate-*')))

    def test_existing_package_and_original_images_are_preserved(self):
        target = self.demo/'package'
        image = self.demo/'source/page-1.png'
        before = hashlib.sha256(image.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, 'NEW_OUTPUT_DIRECTORY'):
            pack(self.manifest,target,'notes')
        self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(),before)

    def test_unknown_text_is_pending_and_blank_manual_page_is_not_complete(self):
        store = NoteReviewStore(self.demo/'package',self.root/'note-work')
        row = store.get('page-1')['packet']['regions'][2]
        self.assertIsNone(row['text'])
        self.assertFalse(row['review']['text_confirmed'])
        image = self.demo/'source/page-1.png'
        add_images(self.root/'ocr', [image])
        item, = AnnotationStore(self.root/'ocr').list_samples()
        self.assertFalse(item['complete'])
        self.assertFalse(item['bbox_review_complete'])

    def test_blank_hierarchy_page_requires_explicit_review(self):
        raw = json.loads(self.manifest.read_bytes())
        raw['documents'][0]['pages'][1]['regions'] = []
        self.manifest.write_text(json.dumps(raw),encoding='utf-8')
        pack(self.manifest,self.root/'blank-hierarchy','hierarchy')
        store = TreeReviewStore(self.root/'blank-hierarchy',self.root/'reviews')
        source = store.source('demo')
        packet = deepcopy(source['initial'])
        # Keep the immutable empty candidate by excluding it instead.
        for node in packet['nodes']:
            if not node['text']:
                node.update(active=False,reason='blank')
            else:
                node['checks'] = dict(text=True,bbox=True,structure=True)
        packet['completion_requested']=True
        packet['pages_reviewed']=[0]
        with self.assertRaisesRegex(ReviewError,'DOCUMENT_NOT_READY'):
            validate_packet(packet,source)
        packet['pages_reviewed']=[0,1]
        validate_packet(packet,source)

    def test_two_store_instances_only_accept_one_stale_revision(self):
        package, work = self.demo/'package',self.root/'concurrent'
        stores = [NoteReviewStore(package,work),NoteReviewStore(package,work)]
        base = stores[0].get('page-1')['packet']

        def request(text):
            packet = deepcopy(base)
            packet['regions'][0].update(text=text,text_sha256=sha_text(text),text_provenance='user_supplied_unverified')
            return ReviewRequest(expected_revision=0,operation_id=str(uuid4()),packet=packet)

        entries = [request('由甲保存'),request('由乙保存')]
        def try_save(pair):
            store, body = pair
            try:
                return store.save('page-1',body)
            except RevisionConflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            first = list(pool.map(try_save,zip(stores,entries)))
        winner, = [result for result in first if result is not None]
        self.assertEqual(stores[1].get('page-1'),winner)
        matching = next(body for body in entries if body.operation_id==winner['last_operation_id'])
        self.assertEqual(stores[1].save('page-1',matching),winner)


if __name__=='__main__':
    unittest.main()
