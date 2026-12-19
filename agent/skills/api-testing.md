---
name: api-testing
description: Use to test an HTTP API endpoint for correct responses, validation and errors.
keywords: api test, test the api, endpoint, status code, request
---
1. Send a valid request and check the status code, the response shape and the values.
2. Send invalid input: missing fields, wrong types, empty and very long values. Expect clear 4xx errors.
3. Check that the same request gives the same result, and that responses arrive in reasonable time.
4. Check error responses: a useful message, the right status code, and no internal details.
5. Turn each check into an automated test with its own request and expected response.
