# Test targets
Owner: fill in who owns these apps
Environment: local POC

## Apps to test
- http://127.0.0.1:8000 (the POC's chat page and its /ask endpoint)
- http://127.0.0.1:8100 (sample login app)

## Not to test
- Production systems and any app not listed above

## Sample login app: acceptance criteria
Pages: /login (sign-in form), /dashboard (signed-in users only), POST /logout.
Test accounts (fake test data):
- demo / Demo@1234: active account
- qa_user / Qa@12345: active account, use this one for lockout tests
- locked_user / Locked@1234: account that is already locked

1. A valid username and password open /dashboard, which shows "Welcome, <name>!".
2. A wrong password or an unknown username shows "Invalid username or password." and stays on the sign-in page.
3. An empty username or password shows "Username and password are required."
4. Leading and trailing spaces in the username are ignored.
5. The account locks after 3 failed attempts in a row, and then shows
   "Account locked. Try again in 15 minutes." even with the right password.
6. A locked account cannot sign in.
7. /dashboard without signing in sends the user to /login.
8. "Sign out" ends the session, shows "You have been signed out.", and /dashboard then sends the user to /login.
9. Fields have visible labels, and errors are announced (role "alert").

Test hook: a POST to http://127.0.0.1:8100/test/reset clears sessions, failed attempts and
lockouts. Run it before each test that depends on a fresh account. It does not reset
locked_user.

## Test rules
- Use test data only
- Keep the pace reasonable: at most 5 requests per second
