import os
import tempfile
import unittest
from unittest.mock import mock_open, patch

from testit_importer_allure.link_patterns import (
    is_valid_url,
    load_allure_properties_patterns,
    parse_link_patterns,
    resolve_link_url,
)


class ParseLinkPatternsTests(unittest.TestCase):
    def test_valid_json(self):
        self.assertEqual(
            parse_link_patterns(
                '{"issue":"https://jira.example/browse/{}","tms":"https://tms.example/{}"}'
            ),
            {
                'issue': 'https://jira.example/browse/{}',
                'tms': 'https://tms.example/{}',
            },
        )

    def test_none_empty_whitespace(self):
        self.assertEqual(parse_link_patterns(None), {})
        self.assertEqual(parse_link_patterns(''), {})
        self.assertEqual(parse_link_patterns('   '), {})

    def test_invalid_json(self):
        self.assertEqual(parse_link_patterns('{bad'), {})

    def test_non_object_json(self):
        self.assertEqual(parse_link_patterns('["issue"]'), {})
        self.assertEqual(parse_link_patterns('"issue"'), {})

    def test_skips_empty_keys_and_values(self):
        self.assertEqual(
            parse_link_patterns('{"issue":"https://a/{}","":"https://b/{}","tms":""}'),
            {'issue': 'https://a/{}'},
        )

    def test_normalizes_type_case(self):
        self.assertEqual(
            parse_link_patterns('{"ISSUE":"https://jira.example/browse/{}"}'),
            {'issue': 'https://jira.example/browse/{}'},
        )


class IsValidUrlTests(unittest.TestCase):
    def test_http_https_ftp(self):
        self.assertTrue(is_valid_url('https://example.com/path'))
        self.assertTrue(is_valid_url('http://example.com'))
        self.assertTrue(is_valid_url('ftp://files.example.com/a'))

    def test_rejects_short_ids_and_empty(self):
        self.assertFalse(is_valid_url(''))
        self.assertFalse(is_valid_url('BUG-88'))
        self.assertFalse(is_valid_url('not a url'))
        self.assertFalse(is_valid_url('www.example.com'))


class ResolveLinkUrlTests(unittest.TestCase):
    def test_valid_url_unchanged(self):
        self.assertEqual(
            resolve_link_url('https://example.com/a', 'issue', {}),
            'https://example.com/a',
        )

    def test_short_id_with_pattern(self):
        patterns = {'issue': 'https://jira.example/browse/{}'}
        self.assertEqual(
            resolve_link_url('BUG-88', 'issue', patterns),
            'https://jira.example/browse/BUG-88',
        )

    def test_short_id_without_pattern(self):
        self.assertIsNone(resolve_link_url('BUG-88', 'issue', {}))
        self.assertIsNone(resolve_link_url('BUG-88', 'issue', None))

    def test_none_or_blank_url(self):
        self.assertIsNone(resolve_link_url(None, 'issue', {}))
        self.assertIsNone(resolve_link_url('  ', 'issue', {'issue': 'https://a/{}'}))

    def test_type_case_insensitive(self):
        patterns = {'issue': 'https://jira.example/browse/{}'}
        self.assertEqual(
            resolve_link_url('BUG-88', 'ISSUE', patterns),
            'https://jira.example/browse/BUG-88',
        )

    def test_missing_placeholder_or_type(self):
        self.assertIsNone(
            resolve_link_url('BUG-88', 'issue', {'issue': 'https://jira.example/browse/'})
        )
        self.assertIsNone(
            resolve_link_url('BUG-88', None, {'issue': 'https://jira.example/browse/{}'})
        )
        self.assertIsNone(
            resolve_link_url('BUG-88', 'tms', {'issue': 'https://jira.example/browse/{}'})
        )

    def test_invalid_resolved_url_skipped(self):
        self.assertIsNone(
            resolve_link_url('BUG-88', 'issue', {'issue': 'not-a-url-{}'})
        )


class LoadAllurePropertiesPatternsTests(unittest.TestCase):
    def test_none_results_dir(self):
        self.assertEqual(load_allure_properties_patterns(None), {})
        self.assertEqual(load_allure_properties_patterns(''), {})

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_allure_properties_patterns(tmp), {})

    def test_parent_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            props = os.path.join(tmp, 'allure.properties')
            with open(props, 'w', encoding='utf-8') as handle:
                handle.write(
                    'allure.link.issue.pattern=https://jira.example/browse/{}\n'
                    'allure.link.tms.pattern=https://tms.example/workItems/{}\n'
                )
            results_dir = os.path.join(tmp, 'allure-results')
            os.mkdir(results_dir)

            self.assertEqual(
                load_allure_properties_patterns(results_dir),
                {
                    'issue': 'https://jira.example/browse/{}',
                    'tms': 'https://tms.example/workItems/{}',
                },
            )

    def test_inside_results_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            props = os.path.join(tmp, 'allure.properties')
            with open(props, 'w', encoding='utf-8') as handle:
                handle.write('allure.link.issue.pattern=https://jira.example/browse/{}\n')

            self.assertEqual(
                load_allure_properties_patterns(tmp),
                {'issue': 'https://jira.example/browse/{}'},
            )

    def test_ignores_comments_and_unrelated_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            props = os.path.join(tmp, 'allure.properties')
            with open(props, 'w', encoding='utf-8') as handle:
                handle.write(
                    '# comment\n'
                    '! another\n'
                    '\n'
                    'allure.results.directory=target\n'
                    'allure.link.issue.pattern=https://jira.example/browse/{}\n'
                )

            self.assertEqual(
                load_allure_properties_patterns(tmp),
                {'issue': 'https://jira.example/browse/{}'},
            )

    def test_empty_patterns_file_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            props = os.path.join(tmp, 'allure.properties')
            with open(props, 'w', encoding='utf-8') as handle:
                handle.write('# only comments\n')

            self.assertEqual(load_allure_properties_patterns(tmp), {})

    def test_oserror_skips_candidate(self):
        with patch('os.path.isfile', return_value=True), \
                patch('builtins.open', mock_open()) as mocked:
            mocked.side_effect = OSError('denied')
            self.assertEqual(load_allure_properties_patterns('/results'), {})


if __name__ == '__main__':
    unittest.main()
