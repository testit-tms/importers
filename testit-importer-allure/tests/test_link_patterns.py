import os
import tempfile
import unittest

from testit_importer_allure.link_patterns import (
    load_allure_properties_patterns,
    parse_link_patterns,
    resolve_link_url,
)


class LinkPatternsTests(unittest.TestCase):
    def test_parse_link_patterns(self):
        self.assertEqual(
            parse_link_patterns(
                '{"issue":"https://jira.example/browse/{}","tms":"https://tms.example/{}"}'
            ),
            {
                'issue': 'https://jira.example/browse/{}',
                'tms': 'https://tms.example/{}',
            },
        )
        self.assertEqual(parse_link_patterns(None), {})
        self.assertEqual(parse_link_patterns('{bad'), {})

    def test_resolve_valid_url_unchanged(self):
        self.assertEqual(
            resolve_link_url('https://example.com/a', 'issue', {}),
            'https://example.com/a',
        )

    def test_resolve_short_id_with_pattern(self):
        patterns = {'issue': 'https://jira.example/browse/{}'}
        self.assertEqual(
            resolve_link_url('BUG-88', 'issue', patterns),
            'https://jira.example/browse/BUG-88',
        )

    def test_resolve_short_id_without_pattern(self):
        self.assertIsNone(resolve_link_url('BUG-88', 'issue', {}))

    def test_load_allure_properties_patterns(self):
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


if __name__ == '__main__':
    unittest.main()
