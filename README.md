# Test IT Importers
The repository contains new versions of importers.

## Compatibility

| Test IT | Allure         |
|---------|----------------|
| 3.5     | 1.2            |
| 4.0     | 1.3            |
| 4.4     | 1.6            |
| 4.5     | 1.6            |
| 4.6     | 1.6            |
| 5.0     | 1.7            |
| 5.2     | 1.8            |
| 5.3     | 1.12.6.post530 |
| 5.4     | 1.12.6.post540 |
| 5.5     | 1.14.5.post550 |
| 5.6     | 1.15.0.post560 |
| 5.7     | 1.16.0.post570 |
| 5.8     | 1.17.0.post580 |
| 6.0     | 1.17.6.post600 |
| Cloud   | 1.18.5         |

 1. [Allure Importer](https://github.com/testit-tms/importers/tree/main/testit-importer-allure)

## E2E

GitHub Actions job `E2E` imports `ci/allure-results` into a dedicated CI project on the stand from secrets `TESTIT_URL` and `TESTIT_PRIVATE_TOKEN`, then checks autotests, results, links and work-item binding. Transient network errors are retried with backoff.
