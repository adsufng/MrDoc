from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from app_doc.importers.yuque.client import YuqueApiError, YuqueClient
from app_doc.importers.yuque.source import YuqueSource
from app_doc.models import Doc, Project


class YuqueImportTest(TestCase):
    @patch.object(YuqueClient, 'get_json')
    def test_imports_published_children_from_a_private_team_book(self, get_json):
        user = User.objects.create_user('reader')
        book = {'id': 7, 'namespace': 'team/guide', 'name': 'Guide', 'public': 0}
        responses = {
            '/user': {'id': 1, 'login': 'reader'},
            '/users/reader/repos': [],
            '/users/1/groups': [{'login': 'team'}],
            '/groups/team/repos': [book],
            '/repos/team/guide': book,
            '/repos/7/toc': [
                {'uuid': 'root', 'type': 'DOC', 'doc_id': 10},
                {'uuid': 'group', 'type': 'TITLE', 'parent_uuid': 'root'},
                {'uuid': 'child', 'type': 'DOC', 'doc_id': 11, 'parent_uuid': 'group'},
            ],
            '/repos/7/docs': [
                {'id': 11, 'type': 'Doc', 'status': 1},
                {'id': 10, 'type': 'Doc', 'status': '1'},
                {'id': 12, 'type': 'Doc', 'status': 0},
            ],
            '/repos/docs/10': {'title': 'Parent', 'body_html': '<p>Introduction</p>'},
            '/repos/docs/11': {'title': 'Child', 'body_html': '<p>Instructions</p>'},
            '/repos/docs/12': {'title': 'Draft', 'body_html': '<p>Unpublished</p>'},
        }
        get_json.side_effect = lambda path, params=None: responses[path]
        with TemporaryDirectory() as tmp:
            call_command('import_yuque', user=user.username, token='test', all_spaces=True,
                         state_file=str(Path(tmp) / 'state.json'), stdout=StringIO())

        project = Project.objects.get(name='Guide')
        docs = Doc.objects.filter(top_doc=project.id)
        self.assertCountEqual(docs.values_list('name', flat=True), ['Parent', 'Child'])
        child = docs.get(name='Child')
        self.assertEqual(child.parent_doc, docs.get(name='Parent').id)
        self.assertEqual(child.pre_content, 'Instructions')

    @patch.object(YuqueClient, 'get_json')
    def test_limit_counts_imported_pages_across_filtered_list_entries(self, get_json):
        client = YuqueClient('test', page_size=2, detail_interval=0)
        get_json.side_effect = [
            {'login': 'reader'}, {'id': 7}, [],
            [{'id': 1, 'status': '0'}, {'id': 2, 'type': 'Sheet'}],
            [{'id': 3, 'status': '1'}, {'id': 4, 'status': '1'}],
            {'title': 'Published', 'body_html': '<p>Text</p>'},
        ]
        pages = list(YuqueSource(client).iter_pages('reader/guide', max_pages=1))
        self.assertEqual([p.source_id for p in pages], ['3'])
        get_json.assert_called_with('/repos/docs/3')

    @patch.object(YuqueClient, 'get_json')
    def test_reads_memberships_beyond_the_first_hundred_teams(self, get_json):
        client = YuqueClient('test')
        first = [{'login': f'team-{i}'} for i in range(100)]
        last = [{'login': 'another-team'}]
        get_json.side_effect = [{'id': 1}, first, last]
        self.assertEqual(client.list_user_groups(), first + last)
        get_json.assert_called_with('/users/1/groups', params={'offset': 100})

    @patch.object(YuqueClient, 'get_json')
    def test_keeps_groups_when_the_next_page_fails(self, get_json):
        first = [{'login': f'team-{i}'} for i in range(100)]
        get_json.side_effect = [{'id': 1}, first, YuqueApiError('Page unavailable')]
        self.assertEqual(YuqueClient('test').list_user_groups(), first)

    @patch.object(YuqueClient, 'get_json')
    def test_keeps_personal_books_when_group_listing_fails(self, get_json):
        get_json.side_effect = [
            {'id': 1, 'login': 'reader'},
            [{'namespace': 'reader/notes', 'public': 0}],
            YuqueApiError('Groups unavailable'),
        ]
        spaces = YuqueSource(YuqueClient('test')).list_spaces()
        self.assertEqual([space.key for space in spaces], ['reader/notes'])
