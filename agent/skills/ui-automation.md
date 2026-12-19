---
name: ui-automation
description: Use to test a web page through the browser with the Playwright MCP tools.
keywords: ui test, test the ui, test the page, browser test, playwright, end to end, e2e
---
1. Open the page with browser_navigate and take a browser_snapshot to see its elements.
2. Find each element by its role and label in the snapshot, such as textbox "Your question".
3. Act like a user: browser_type into fields, browser_click buttons, and wait for the result.
4. Check the result: the expected text is on the page, and the console and network show no errors.
5. Repeat with edge cases: empty input, very long text, special characters, slow responses.
6. Record each step and its result, and take a screenshot when a check fails.
