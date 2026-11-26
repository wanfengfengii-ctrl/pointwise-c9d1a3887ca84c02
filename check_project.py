"""Run this project's full unittest suite and the unmarked-group linkage check."""
import sys
import traceback
import unittest


def run_unittest():
    suite = unittest.defaultTestLoader.discover('tests', top_level_dir='.')
    if suite.countTestCases():
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    else:
        print('No tests discovered in tests/', file=sys.stderr)
        result = unittest.TestResult()
    for status, failed_cases in (
        ('FAIL', (test for test, _ in result.failures)),
        ('ERROR', (test for test, _ in result.errors)),
        ('UNEXPECTED_SUCCESS', result.unexpectedSuccesses),
    ):
        for test in failed_cases:
            print(f'{status} {test.id()}')
    successful = result.testsRun > 0 and result.wasSuccessful()
    print(f'TEST SUMMARY total={result.testsRun} failures={len(result.failures)} '
          f'errors={len(result.errors)} skipped={len(result.skipped)} '
          f'expected_failures={len(result.expectedFailures)} '
          f'unexpected_successes={len(result.unexpectedSuccesses)} '
          f'result={"PASS" if successful else "FAIL"}')
    return successful


def run_group_linkage_check():
    try:
        from mountgroup.scenario import verify_group_linkage
        records = verify_group_linkage()
    except Exception:  # noqa: BLE001 - 验证入口必须把任何断言/异常转为失败退出
        print('GROUP-CHECK FAIL：失标组联动断言未通过', file=sys.stderr)
        traceback.print_exc()
        return False
    for record in records:
        print(f'GROUP-CHECK PASS {record["case_id"]} {record}')
    print('GROUP-CHECK SUMMARY result=PASS cases='
          + ','.join(record['case_id'] for record in records))
    return True


def main():
    tests_pass = run_unittest()
    groups_pass = run_group_linkage_check() if tests_pass else False
    return 0 if tests_pass and groups_pass else 1


if __name__ == '__main__':
    raise SystemExit(main())
