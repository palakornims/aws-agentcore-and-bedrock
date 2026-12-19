---
name: test-report
description: Use to write the final report after a test run, as a Markdown document.
keywords: final report, test report document, generate report, write the report
---
Write the report in Markdown with these sections, in this order:
1. **Summary**: what was tested, and the totals: run, passed, failed, not run. One line verdict.
2. **Environment**: app URL, browser, date.
3. **Results**: a table with columns ID, Test, Acceptance criterion, Result (PASS, FAIL or NOT RUN), Notes.
   Mark PASS only if the test ran and you saw the expected result.
4. **Bugs found**: one section per failure, using the bug-report skill. Quote the exact text you saw.
5. **Not covered**: what you did not test and why.
Keep it factual. Do not include passwords other than the listed test accounts.
