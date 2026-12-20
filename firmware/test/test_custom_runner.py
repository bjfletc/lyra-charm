import re

import click
from platformio.test.result import TestCase, TestStatus
from platformio.test.runners.base import TestRunnerBase

_PASS_RE = re.compile(r"^\s*\[PASS\]\s+(\S+)\s*$")
_FAIL_RE = re.compile(r"^\s*\[FAIL\]\s+(\S+)(?:\s*->\s*(.*))?\s*$")


class CustomTestRunner(TestRunnerBase):
    """Parses the zero-dependency Lyra native C++17 test runner output."""

    def on_testing_line_output(self, line):
        if self.options.verbose:
            click.echo(line, nl=False)

        stripped = line.strip()
        pass_match = _PASS_RE.match(stripped)
        if pass_match:
            tc = TestCase(name=pass_match.group(1), status=TestStatus.PASSED)
            self.test_suite.add_case(tc)
            if not self.options.verbose:
                click.echo(tc.humanize())
            return

        fail_match = _FAIL_RE.match(stripped)
        if fail_match:
            tc = TestCase(
                name=fail_match.group(1),
                status=TestStatus.FAILED,
                message=(fail_match.group(2) or "").strip() or None,
            )
            self.test_suite.add_case(tc)
            if not self.options.verbose:
                click.echo(tc.humanize())
            return

        if stripped.startswith("Summary:"):
            self.test_suite.on_finish()
