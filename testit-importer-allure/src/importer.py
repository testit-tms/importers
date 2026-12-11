"""The module provides functionality for importing result to TMS"""
import logging
import os
import dataclasses
from datetime import datetime
from typing import Any, Dict, List, Optional

from adapters_api.model.attachment_put_model import AttachmentPutModel

from .apiclient import ApiClient
from .configurator import Configurator
from .link_patterns import resolve_link_url
from .models.status_type import StatusType
from .parser import Parser
from .converter import Converter
from .models import Link, LinkType, StepResult, TestResult


# TODO: Refactoring after adding parsing models


@dataclasses.dataclass
class Importer:
    """Class representing an importer"""

    def __init__(self, parser: Parser, api_client: ApiClient, config: Configurator):
        self.__parser = parser
        self.__api_client = api_client
        self.__project_id = config.get_project_id()
        self.__testrun_id = config.specified_testrun
        self.__testrun_name = config.specified_testrun_name
        self.__configuration_id = config.get_configuration_id()
        self.__ignore_namespace_name = config.get_ignore_package_name()
        self.__include_reruns = config.get_include_reruns()
        self.__simplified_tags = config.get_simplified_tags()
        self.__path_to_results = config.get_path()
        self.__test_run_tags = config.get_test_run_tags()
        self.__test_run_links = config.get_test_run_links()
        self.__link_patterns = config.get_link_patterns() or {}

    def send_result(self) -> int:
        """Function imports result to TMS."""
        data_tests, data_containers = self.__parser.parse_results()
        data_fixtures: Dict = self.__form_fixtures(data_containers)
        error_count = self.__parser.get_error_count()

        self.__set_test_run()
        status_codes = self.__api_client.get_status_codes(self.__project_id)

        for history_id in data_tests:  # str
            test_results = data_tests[history_id]
            test_results_with_start = []

            for test_result in test_results:
                try:
                    prefix = '' if 'uuid' in test_result else '@'
                    test_results_with_start.append((int(test_result[prefix + 'start']), test_result))
                except Exception as exc:
                    error_count += 1
                    logging.error('Prepare result "%s" status: %s', history_id, exc)

            sorted_test_results_by_start = [
                item[1] for item in sorted(test_results_with_start, key=lambda item: item[0])]

            if self.__include_reruns:
                error_count += self.__send_test_results(
                    sorted_test_results_by_start, data_fixtures, history_id, status_codes)

                continue

            error_count += self.__send_test_results(
                sorted_test_results_by_start[-1:], data_fixtures, history_id, status_codes)

        if error_count:
            logging.error('Import completed with %s error(s)', error_count)

        return error_count

    def __send_test_results(
            self,
            test_results: List[Dict],
            data_fixtures: Dict,
            history_id: str,
            status_codes: List[str]) -> int:
        error_count = 0

        for test_result in test_results:
            try:
                self.__send_test_result(test_result, data_fixtures, history_id, status_codes)
            except Exception as exc:
                error_count += 1
                logging.error('Import result "%s" status: %s', history_id, exc)

        return error_count

    def __send_test_result(self, test: Dict, data_fixtures: Dict, history_id: str, status_codes: List[str]) -> None:
        test_result = self.__form_test_result(test, data_fixtures, history_id)

        autotest = self.__api_client.get_autotest(
            Converter.build_autotests_search_post_request(
                self.__project_id,
                test_result.get_external_id())
        )

        if not autotest:
            autotest_id = self.__api_client.create_autotest(
                Converter.test_result_to_create_autotest_request(test_result, self.__project_id)
            )
        else:
            autotest_id = autotest[0].id

            test_result.set_is_flaky(autotest[0].is_flaky)

            self.__api_client.update_autotest(
                Converter.test_result_to_update_autotest_request(test_result, self.__project_id)
            )

        for work_item_id in test_result.get_work_item_ids():
            self.__api_client.link_autotest(autotest_id, work_item_id)

        self.__api_client.send_test_result(
            self.__testrun_id,
            Converter.test_result_to_testrun_result_post_model(test_result, self.__configuration_id, status_codes)
        )

    def __form_test_result(self, test: Dict, data_fixtures: Dict, history_id: str) -> TestResult:  # noqa: C901
        prefix = '' if 'uuid' in test else '@'
        test_result = TestResult()

        if 'name' not in test and 'fullName' in test:
            test['name'] = test['fullName']

        step_results = self.__form_steps(test.get('steps', None))
        started_on = datetime.fromtimestamp(int(test[prefix + 'start']) / 1000.0)
        completed_on = datetime.fromtimestamp(int(test[prefix + 'stop']) / 1000.0)
        title = test['name']
        description = self.__get_description(test.get('description', None))
        outcome = 'blocked'
        status_type = self.__parse_status_type(test, prefix)

        if prefix + 'status' in test:
            outcome = test[prefix + 'status']

        test_result \
            .set_external_id(history_id) \
            .set_outcome(outcome) \
            .set_status_type(status_type) \
            .set_title(title) \
            .set_description(description) \
            .set_step_results(step_results) \
            .set_started_on(started_on) \
            .set_completed_on(completed_on)

        if 'labels' in test:
            self.__set_data_from_labels(test_result, test['labels'])

        if 'attachments' in test:
            attachment_ids = self.__send_attachments(test['attachments'])

            test_result.set_attachments(attachment_ids)

        self.__form_setup_teardown(test_result, data_fixtures, test.get('uuid', None), prefix)

        if 'links' in test:
            links = self.__form_links(test['links'])

            test_result.set_links(links)

        if 'statusDetails' in test and test['statusDetails']:
            traces = test['statusDetails'].get('trace')

            test_result.set_traces(traces)

            if 'message' in test['statusDetails']:
                message = test['statusDetails']['message']

                test_result.set_message(message)

        if 'parameters' in test:
            parameters = self.__form_parameters(test['parameters'])

            test_result.set_parameters(parameters)

        if prefix + 'stop' in test:
            duration = (int(test[prefix + 'stop']) - int(test[prefix + 'start']))

            test_result.set_duration(duration)

        return test_result

    @staticmethod
    def __parse_status_type(test: Dict, prefix: str) -> StatusType:
        if not prefix + 'status' in test or test[prefix + 'status'] == 'skipped':
            return StatusType.INCOMPLETE
        if test[prefix + 'status'] == 'passed':
            return StatusType.SUCCEEDED

        return StatusType.FAILED

    def __set_test_run(self) -> None:
        if self.__testrun_id is not None:
            self.__api_client.apply_test_run_tags_and_links(
                self.__testrun_id,
                self.__test_run_tags,
                self.__test_run_links,
            )
            return

        if self.__testrun_name is not None:
            test_run_name = f'{self.__testrun_name} {datetime.today().strftime("%d %b %Y %H:%M:%S")}'
        else:
            test_run_name = f'AllureRun {datetime.today().strftime("%d %b %Y %H:%M:%S")}'
        self.__testrun_id = self.__api_client.create_test_run(
            self.__project_id,
            test_run_name,
            self.__test_run_tags,
            self.__test_run_links,
        )

    def __send_attachments(self, attachments) -> List[AttachmentPutModel]:
        attachment_ids = []

        if attachments:
            if 'attachment' in attachments:
                attachments = self.__wrap_to_list(attachments['attachment'])

            prefix = '' if 'source' in attachments[0] else '@'

            for attachment in attachments:
                path = os.path.join(self.__path_to_results, f"{attachment[prefix + 'source']}")

                attachment_id: AttachmentPutModel = self.__api_client.upload_attachment(path)

                if attachment_id:
                    attachment_ids.append(attachment_id)

                self.__parser.clean_attachment(f"{attachment[prefix + 'source']}")

        return attachment_ids

    @staticmethod
    def __wrap_to_list(value: Any) -> List:
        if isinstance(value, list):
            return value
        else:
            return [value]

    @staticmethod
    def __get_description(allure_description: Any):
        if isinstance(allure_description, str):
            return allure_description
        if isinstance(allure_description, dict):
            return allure_description.get('#text', None)

        return None

    def __set_data_from_labels(self, test_result: TestResult, allure_labels: List) -> None:
        labels_dictionary = {}
        labels = []
        tags = []
        work_item_ids = []

        if allure_labels:
            allure_labels, prefix = self.__parse_xml(allure_labels, 'label', 'value')

            for label in allure_labels:
                if label[prefix + 'name'] == 'testcase':
                    work_item_ids.append(label[prefix + 'value'])
                else:
                    full = f"{label[prefix + 'name']}::{label[prefix + 'value']}"
                    value = label[prefix + 'value'] if self.__simplified_tags else full
                    labels_dictionary[label[prefix + 'name']] = label[prefix + 'value']

                    if self.__simplified_tags and value in tags:
                        continue

                    tags.append(value)
                    labels.append(Converter.label_to_label_post_model(value))

        main_suites = self.__get_main_suites(labels_dictionary)
        sub_suite = self.__get_sub_suite(labels_dictionary)
        main_suites_str = '.'.join(main_suites)

        test_result \
            .set_labels(labels) \
            .set_tags(tags) \
            .set_namespace(main_suites_str) \
            .set_classname(sub_suite) \
            .set_work_item_ids(work_item_ids)

    def __get_main_suites(self, labels_dictionary: Dict) -> List:
        parent_suite_name = 'parentSuite'
        suite_name = 'suite'
        package_name = 'package'
        main_suites = []

        if parent_suite_name in labels_dictionary.keys() and labels_dictionary[parent_suite_name]:
            main_suites.append(labels_dictionary[parent_suite_name])

            if self.__ignore_namespace_name:
                return main_suites

        if suite_name in labels_dictionary.keys() and labels_dictionary[suite_name]:
            main_suites.append(labels_dictionary[suite_name])

        if not main_suites and not self.__ignore_namespace_name and \
                package_name in labels_dictionary.keys() and labels_dictionary[package_name]:
            packages_str = labels_dictionary[package_name]
            packages = packages_str.split('.')

            while packages and not packages[-1]:
                del packages[-1]

            if packages:
                main_suites.append(packages[-1])

        return main_suites

    @staticmethod
    def __get_sub_suite(labels_dictionary: Dict) -> Optional[str]:
        sub_suite_name = 'subSuite'
        test_class_name = 'testClass'

        if sub_suite_name in labels_dictionary.keys() and labels_dictionary[sub_suite_name]:
            return labels_dictionary[sub_suite_name]

        if test_class_name in labels_dictionary.keys() and labels_dictionary[test_class_name]:
            test_class_str = labels_dictionary[test_class_name]
            return test_class_str.split('.')[-1]

        return None

    @staticmethod
    def __parse_xml(data, key, value):
        if isinstance(data, dict) and key in data:
            data = data[key] if isinstance(data[key], list) else [data[key]]

        prefix = '' if data and value in data[0] else '@'

        return data, prefix

    def __form_links(self, allure_links):
        links = []

        if allure_links:
            for allure_link in allure_links:
                resolved_url = resolve_link_url(
                    allure_link.get('url'),
                    allure_link.get('type'),
                    self.__link_patterns,
                )
                if not resolved_url:
                    logging.warning(
                        'Skipping link with wrong URL or no URL: %s',
                        allure_link,
                    )
                    continue

                link = Link()
                link.set_url(resolved_url)

                if 'type' in allure_link and allure_link['type'].title() in (
                        LinkType.RELATED,
                        LinkType.BLOCKED_BY,
                        LinkType.DEFECT,
                        LinkType.ISSUE,
                        LinkType.REQUIREMENT,
                        LinkType.REPOSITORY):
                    link.set_link_type(allure_link['type'].title())

                if 'name' in allure_link:
                    link.set_title(str(allure_link['name']))

                links.append(link)

        return links

    def __form_steps(self, steps):
        step_results = []

        if steps:
            steps, prefix = self.__parse_xml(steps, 'step', 'status')

            sorted_steps_by_start = sorted(steps, key=lambda s: s[prefix + 'start'])

            for step in sorted_steps_by_start:
                if 'name' not in step:
                    continue

                attachment_ids = self.__send_attachments(step['attachments']) if 'attachments' in step else []
                outcome = step[prefix + 'status'].title() if \
                    prefix + 'status' in step and step[prefix + 'status'] in ('passed', 'skipped') else 'Failed'

                step_result = StepResult()

                step_result \
                    .set_title(step['name']) \
                    .set_outcome(outcome) \
                    .set_attachments(attachment_ids)

                if 'steps' in step:
                    inner_results_step_results = self.__form_steps(step['steps'])

                    step_result.set_step_results(inner_results_step_results)

                if prefix + 'start' in step:
                    started_on = datetime.fromtimestamp(int(step[prefix + 'start']) / 1000.0)

                    step_result.set_started_on(started_on)

                if prefix + 'stop' in step:
                    completed_on = datetime.fromtimestamp(int(step[prefix + 'stop']) / 1000.0)
                    duration = int(step[prefix + 'stop']) - int(step[prefix + 'start'])

                    step_result \
                        .set_completed_on(completed_on) \
                        .set_duration(duration)

                if 'parameters' in step:
                    parameters = self.__form_parameters(step['parameters'])

                    step_result.set_parameters(parameters)

                step_results.append(step_result)

        return step_results

    def __form_parameters(self, allure_parameters):
        parameters = {}

        if allure_parameters:
            allure_parameters, prefix = self.__parse_xml(allure_parameters, 'parameter', 'value')

            for parameter in allure_parameters:
                if parameter is None:
                    continue

                parameters[parameter[prefix + 'name']] = str(
                    parameter[prefix + 'value']) if prefix + 'value' in parameter else ''

        return parameters

    def __form_fixtures(self, data_containers: Dict) -> Dict:
        data_fixtures = {}

        for container in data_containers.values():
            if not container.get('start') and not container.get('@start'):
                continue

            container['befores'] = self.__form_steps(container.get('befores'))
            container['afters'] = self.__form_steps(container.get('afters'))

            data_fixtures = self.__fill_data_fixtures(data_fixtures, container)

        return data_fixtures

    @staticmethod
    def __fill_data_fixtures(data_fixtures: Dict, container: Dict) -> Dict:
        for test_uuid in container['children']:
            if test_uuid not in data_fixtures.keys():
                data_fixtures[test_uuid] = []

            data_fixtures[test_uuid].append(container)

        return data_fixtures

    @staticmethod
    def __form_setup_teardown(test_result: TestResult, data_fixtures: Dict, test_uuid: str, prefix: str):
        setup_results = []
        teardown_results = []

        if test_uuid and test_uuid in data_fixtures:
            fixtures_for_test = data_fixtures[test_uuid]
            sorted_fixtures_for_test_by_start = sorted(
                fixtures_for_test, key=lambda f: f[prefix + 'start'])

            for fixture in sorted_fixtures_for_test_by_start:
                step_results = fixture.get('befores')
                setup_results += step_results
                step_results = fixture.get('afters')
                teardown_results = step_results + teardown_results

        test_result \
            .set_setup_results(setup_results) \
            .set_teardown_results(teardown_results)
